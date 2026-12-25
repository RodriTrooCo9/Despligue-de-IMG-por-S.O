import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml
from ansible.inventory.manager import InventoryManager
from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar, trust_as_template
from ansible.vars.hostvars import HostVars
from ansible.vars.manager import VariableManager

REPO_ROOT = Path(__file__).resolve().parent.parent
UNSET = object()


class TestOSProvisioningMigration(unittest.TestCase):
    @staticmethod
    def _git_ignored_paths(rel_paths):
        if not rel_paths:
            return set()
        try:
            res = subprocess.run(
                ["git", "check-ignore", "--stdin", "-z"],
                input="\0".join(rel_paths) + "\0",
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            if res.returncode in {0, 1}:
                return {p for p in res.stdout.split("\0") if p}
        except FileNotFoundError:
            pass

        # Fallback si no hay binario git o el directorio no es un worktree git.
        ignored = set()
        for rel in rel_paths:
            p = Path(rel)
            parts = p.parts
            if rel == "inventory/nodes.csv":
                ignored.add(rel)
            elif len(parts) == 3 and parts[0] == "inventory" and parts[2] == "generated.yml":
                ignored.add(rel)
            elif (
                len(parts) == 5
                and parts[0] == "inventory"
                and parts[2:] in {("group_vars", "all", "netboot.yml"), ("group_vars", "all", "local.yml")}
            ):
                ignored.add(rel)
            elif parts[:2] == ("openstack", "generated") and p.name != ".gitkeep":
                ignored.add(rel)
            elif parts[:2] == ("openstack", "secrets") and not (
                ".example" in p.name or p.suffix == ".md"
            ):
                ignored.add(rel)
            elif parts[:2] == ("openstack", "inventory") and not (
                p.name.endswith(".example") or p.suffix == ".md"
            ):
                ignored.add(rel)
        return ignored

    def test_no_legacy_lab_hardcodes(self):
        forbidden = [
            "nodo-306",
            "nodo-314",
            "nodo-315",
            "nodo-269",
            "nodo-279",
            "nodo-280",
            "nodo-320",
            "nodo-321",
            "n306",
            "n123",
            "aget-ic",
            "10.100.29.",
            "192.168.29.25",
            "64:00:6a:2a:*:*:*",
        ]
        scan_dirs = ["ansible", "inventory", "cloud-init", "scripts", "openstack", "docs"]
        candidates = []
        for d in scan_dirs:
            base = REPO_ROOT / d
            if not base.exists():
                continue
            for path in base.rglob("*"):
                if not path.is_file() or path.suffix in {".pyc", ".png", ".jpg", ".kernel", ".initramfs", ".qcow2"}:
                    continue
                if "ARRANQUE_PXE_DETALLADO.md" in path.name:
                    continue
                candidates.append(path)

        rel_map = {path.relative_to(REPO_ROOT).as_posix(): path for path in candidates}
        ignored = self._git_ignored_paths(list(rel_map.keys()))

        for rel, path in rel_map.items():
            if rel in ignored:
                continue
            content = path.read_text(encoding="utf-8", errors="ignore")
            for token in forbidden:
                # Un usuario prohibido debe ser un identificador completo.
                # No incluir el contenido del inventario en errores de CI.
                found = token in content
                if found and token in {"n306", "n123", "aget-ic"}:
                    found = bool(re.search(rf"(?<![\w-]){re.escape(token)}(?![\w-])", content))
                self.assertFalse(
                    found,
                    f"Dato hardcodeado del laboratorio anterior '{token}' encontrado en {path}",
                )

    def test_git_ignored_paths_excludes_local_generated_and_keeps_versioned(self):
        sample = [
            "inventory/nodes.csv",
            "inventory/nodes.example.csv",
            "inventory/prod/generated.yml",
            "inventory/prod/group_vars/all/vars.yml",
            "inventory/prod/group_vars/all/local.yml",
            "openstack/generated/.gitkeep",
            "openstack/generated/local-nodes.yml",
        ]
        ignored = self._git_ignored_paths(sample)
        self.assertIn("inventory/nodes.csv", ignored)
        self.assertIn("inventory/prod/generated.yml", ignored)
        self.assertIn("inventory/prod/group_vars/all/local.yml", ignored)
        self.assertIn("openstack/generated/local-nodes.yml", ignored)
        self.assertNotIn("inventory/nodes.example.csv", ignored)
        self.assertNotIn("inventory/prod/group_vars/all/vars.yml", ignored)
        self.assertNotIn("openstack/generated/.gitkeep", ignored)

    def test_no_excluded_services_in_ansible(self):
        excluded = ["rke2", "cilium", "coroot", "prometheus", "grafana", "alertmanager", "nexus"]
        for path in (REPO_ROOT / "ansible").rglob("*"):
            if not path.is_file():
                continue
            content = path.read_text(encoding="utf-8", errors="ignore").lower()
            for token in excluded:
                self.assertNotIn(
                    token,
                    content,
                    f"Referencia a servicio excluido '{token}' encontrada en {path}",
                )

    def test_dnsmasq_template_fixes(self):
        tpl = (REPO_ROOT / "ansible/roles/pxe_controller/templates/dnsmasq.conf.j2").read_text(encoding="utf-8")
        self.assertIn("pxe_allowed_mac_prefix", tpl)
        self.assertIn("difference(groups['pxe_controller'])", tpl)

    def test_baremetal_template_fixes(self):
        tpl = (REPO_ROOT / "ansible/roles/ironic/templates/baremetal.yaml.j2").read_text(encoding="utf-8")
        self.assertIn("difference(groups['pxe_controller'])", tpl)
        self.assertIn("boot_mode:", tpl)

    def test_ironic_service_unified_shared_volume(self):
        tpl = (REPO_ROOT / "ansible/roles/ironic/templates/ironic-conductor.service.j2").read_text(encoding="utf-8")
        self.assertIn(":/shared:rw", tpl)
        self.assertNotIn("/shared/html:rw", tpl)
        self.assertNotIn("/shared/tftpboot:rw", tpl)

    def test_metal3_initializes_only_empty_database(self):
        unit = (REPO_ROOT / "ansible/roles/ironic/templates/ironic-conductor.service.j2").read_text()
        startup = unit.split("/bin/bash -ec '", 1)[1].split("'", 1)[0]
        self.assertTrue(startup.endswith("exec /usr/bin/runironic"))
        with tempfile.TemporaryDirectory() as tmp:
            database = Path(tmp) / "ironic.sqlite"
            probe = startup.replace("/data/db/ironic.sqlite", '"$DB"').replace(
                "exec /usr/bin/runironic", 'echo "$IRONIC_SKIP_DBSYNC"'
            )
            for content, expected in [(None, ""), (b"", ""), (b"existing", "true")]:
                if content is not None:
                    database.write_bytes(content)
                result = subprocess.check_output(["bash", "-ec", probe], env={"DB": str(database)}, text=True)
                self.assertEqual(result.strip(), expected)

    def test_prod_vars_mac_prefix_has_six_octets(self):
        vars_text = (REPO_ROOT / "inventory/prod/group_vars/all/vars.yml").read_text(encoding="utf-8")
        match = re.search(r'pxe_allowed_mac_prefix:\s*"([^"]+)"', vars_text)
        self.assertIsNotNone(match, "Falta pxe_allowed_mac_prefix en inventory/prod/group_vars/all/vars.yml")
        octets = match.group(1).split(":")
        self.assertEqual(len(octets), 6, f"pxe_allowed_mac_prefix debe tener 6 octetos, tiene {len(octets)}")


class TestProvisioningContracts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._clean_inv_dir = tempfile.TemporaryDirectory()
        base = Path(cls._clean_inv_dir.name)
        (base / "group_vars" / "all").mkdir(parents=True)
        shutil.copy2(REPO_ROOT / "inventory/prod/hosts.yml", base / "hosts.yml")
        shutil.copy2(REPO_ROOT / "inventory/prod/group_vars/all/vars.yml", base / "group_vars/all/vars.yml")
        cls._clean_prod_hosts = base / "hosts.yml"

    @classmethod
    def tearDownClass(cls):
        cls._clean_inv_dir.cleanup()

    @classmethod
    def _load_inventory(cls, inventory_rel="inventory/prod/hosts.yml"):
        loader = DataLoader()
        inv_path = str(cls._clean_prod_hosts) if inventory_rel == "inventory/prod/hosts.yml" else str(REPO_ROOT / inventory_rel)
        inventory = InventoryManager(loader=loader, sources=[inv_path])
        variable_manager = VariableManager(loader=loader, inventory=inventory)
        hostvars = HostVars(inventory=inventory, variable_manager=variable_manager, loader=loader)
        return loader, inventory, variable_manager, hostvars

    @classmethod
    def _build_templar(
        cls,
        inventory_rel="inventory/prod/hosts.yml",
        host_name="node-01",
        var_overrides=None,
        hostvar_overrides=None,
    ):
        loader, inventory, variable_manager, _ = cls._load_inventory(inventory_rel)
        plain_hostvars = {}
        for h_name in inventory.hosts:
            h_obj = inventory.get_host(h_name)
            h_vars = dict(variable_manager.get_vars(host=h_obj, include_hostvars=False))
            if hostvar_overrides and h_name in hostvar_overrides:
                for k, v in hostvar_overrides[h_name].items():
                    if v is UNSET:
                        h_vars.pop(k, None)
                    else:
                        h_vars[k] = v
            plain_hostvars[h_name] = h_vars

        base_vars = dict(plain_hostvars[host_name])
        base_vars["hostvars"] = plain_hostvars
        if var_overrides:
            for k, v in var_overrides.items():
                if v is UNSET:
                    base_vars.pop(k, None)
                else:
                    base_vars[k] = v
        return Templar(loader=loader, variables=base_vars), base_vars

    @classmethod
    def _render_template(
        cls,
        template_rel,
        inventory_rel="inventory/prod/hosts.yml",
        host_name="node-01",
        var_overrides=None,
        hostvar_overrides=None,
    ):
        templar, _ = cls._build_templar(
            inventory_rel=inventory_rel,
            host_name=host_name,
            var_overrides=var_overrides,
            hostvar_overrides=hostvar_overrides,
        )
        tpl_text = (REPO_ROOT / template_rel).read_text(encoding="utf-8")
        return templar.template(trust_as_template(tpl_text))

    # 1. Nombre de PC y dominio
    def test_hostname_and_domain_propagation_across_templates(self):
        for inv_rel, expected_domain in [
            ("inventory/prod/hosts.yml", "baremetal.local"),
        ]:
            _, inventory, variable_manager, _ = self._load_inventory(inv_rel)
            targets = inventory.groups["pxe_targets"].get_hosts()
            seen_names = set()
            for host in targets:
                h_vars = variable_manager.get_vars(host=host, include_hostvars=False)
                self.assertEqual(h_vars["provisioning_domain"], expected_domain)
                cname = h_vars["cluster_hostname"]
                self.assertRegex(cname, r"^[a-zA-Z0-9][a-zA-Z0-9-]{0,62}$")
                self.assertNotIn(cname, seen_names)
                seen_names.add(cname)

        overrides = {
            "node-01": {
                "cluster_hostname": "custom-pc-01",
            }
        }
        common_vars = {
            "provisioning_domain": "baremetal.local",
            "ironic_ssh_pubkey": "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestKey test@baremetal",
        }

        cfg_raw = self._render_template(
            "ansible/roles/ironic/templates/configdrive.json.j2",
            host_name="node-01",
            var_overrides=common_vars,
            hostvar_overrides=overrides,
        )
        cfg = json.loads(cfg_raw)
        self.assertEqual(cfg["meta_data"]["hostname"], "custom-pc-01")
        self.assertEqual(cfg["meta_data"]["name"], "custom-pc-01")
        ud = yaml.safe_load(cfg["user_data"])
        self.assertEqual(ud["hostname"], "custom-pc-01")
        self.assertEqual(ud["fqdn"], "custom-pc-01.baremetal.local")

        bm_raw = self._render_template(
            "ansible/roles/ironic/templates/baremetal.yaml.j2",
            host_name="node-03",
            var_overrides=common_vars,
            hostvar_overrides=overrides,
        )
        bm = yaml.safe_load(bm_raw)
        bm_names = [n["name"] for n in bm["nodes"]]
        self.assertIn("custom-pc-01", bm_names)
        self.assertNotIn("node-01", bm_names)

        dnsmasq_raw = self._render_template(
            "ansible/roles/pxe_controller/templates/dnsmasq.conf.j2",
            host_name="node-03",
            var_overrides=common_vars,
            hostvar_overrides=overrides,
        )
        self.assertIn("dhcp-host=00:00:00:00:00:01,set:known,10.200.29.10,custom-pc-01,infinite", dnsmasq_raw)

        defaults_tpl = (REPO_ROOT / "ansible/roles/debian_netboot/defaults/main.yml").read_text(encoding="utf-8")
        templar, _ = self._build_templar(var_overrides={"provisioning_domain": "baremetal.local"})
        rendered_defaults = yaml.safe_load(templar.template(trust_as_template(defaults_tpl)))
        self.assertEqual(rendered_defaults["debian_netboot_domain"], "baremetal.local")

        netboot_tasks = (REPO_ROOT / "ansible/roles/debian_netboot/tasks/main.yml").read_text(encoding="utf-8")
        self.assertIn("hostvars[item.key].cluster_hostname | default(item.key)", netboot_tasks)
        ipxe_raw = self._render_template(
            "ansible/roles/debian_netboot/templates/installer.ipxe.j2",
            var_overrides={
                "debian_netboot_url": "http://10.200.29.30:8088",
                "debian_netboot_network": {"netmask": "255.255.255.0"},
                "debian_netboot_gateway": "10.200.29.1",
                "debian_netboot_dns": "1.1.1.1",
                "debian_netboot_domain": rendered_defaults["debian_netboot_domain"],
                "node": {
                    "name": "custom-pc-01",
                    "disk": "/dev/sda",
                    "mac": "00:00:00:00:00:01",
                    "attempt": "try1",
                    "address": "10.200.29.10",
                },
            },
        )
        self.assertIn("hostname=custom-pc-01 domain=baremetal.local", ipxe_raw)

        ci_ud_raw = self._render_template(
            "cloud-init/templates/user-data.j2",
            var_overrides={
                "cluster_hostname": "custom-pc-01",
                "provisioning_domain": "baremetal.local",
                "ssh_public_key": "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestKey test@baremetal",
            },
        )
        ci_ud = yaml.safe_load(ci_ud_raw)
        self.assertEqual(ci_ud["hostname"], "custom-pc-01")
        self.assertEqual(ci_ud["fqdn"], "custom-pc-01.baremetal.local")
        self.assertTrue(ci_ud["manage_etc_hosts"])

    # 2. Contraseña y llave SSH
    def test_configdrive_updates_apt_only_for_requested_packages(self):
        for packages in ([], ["qemu-guest-agent"]):
            rendered = self._render_template(
                "ansible/roles/ironic/templates/configdrive.json.j2",
                var_overrides={"ironic_extra_packages": packages},
            )
            data = yaml.safe_load(json.loads(rendered)["user_data"])
            if packages:
                self.assertEqual(data["packages"], packages)
            else:
                self.assertNotIn("packages", data)
            self.assertIs(data["package_update"], bool(packages))

    def test_configdrive_password_ssh_key_and_no_default_collision(self):
        pw_hash = "$6$saltsalt$1234567890abcdef1234567890abcdef"
        ssh_key = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestKey admin@cluster"

        cases = [
            {
                "name": "password_hash_and_pwauth_without_ssh_key",
                "overrides": {
                    "node_user": "debian",
                    "ironic_ssh_pubkey": "",
                    "target_user_password_hash": pw_hash,
                    "target_ssh_pwauth": True,
                },
                "expect_lock": False,
                "expect_pw": True,
                "expect_pwauth": True,
                "expect_key": False,
            },
            {
                "name": "password_hash_and_ssh_key_pwauth_false",
                "overrides": {
                    "node_user": "debian",
                    "ironic_ssh_pubkey": ssh_key,
                    "target_user_password_hash": pw_hash,
                    "target_ssh_pwauth": False,
                },
                "expect_lock": False,
                "expect_pw": True,
                "expect_pwauth": False,
                "expect_key": True,
            },
            {
                "name": "ssh_key_only_locked_password",
                "overrides": {
                    "node_user": "debian",
                    "ironic_ssh_pubkey": ssh_key,
                    "target_user_password_hash": "",
                    "target_ssh_pwauth": False,
                },
                "expect_lock": True,
                "expect_pw": False,
                "expect_pwauth": False,
                "expect_key": True,
            },
        ]

        for case in cases:
            with self.subTest(case=case["name"]):
                rendered = self._render_template(
                    "ansible/roles/ironic/templates/configdrive.json.j2",
                    host_name="node-01",
                    var_overrides=case["overrides"],
                )
                data = json.loads(rendered)
                self.assertIsInstance(data["user_data"], str)
                self.assertTrue(data["user_data"].startswith("#cloud-config\n"))
                ud = yaml.safe_load(data["user_data"])
                self.assertNotIn("default", ud["users"])
                self.assertEqual(len(ud["users"]), 1)
                user_entry = ud["users"][0]
                self.assertEqual(user_entry["name"], "debian")
                self.assertIs(user_entry["lock_passwd"], case["expect_lock"])
                self.assertIs(ud["ssh_pwauth"], case["expect_pwauth"])
                if case["expect_pw"]:
                    self.assertEqual(user_entry["passwd"], pw_hash)
                else:
                    self.assertNotIn("passwd", user_entry)
                if case["expect_key"]:
                    self.assertEqual(user_entry["ssh_authorized_keys"], [ssh_key])
                    self.assertEqual(data["meta_data"]["public_keys"]["0"], ssh_key)
                else:
                    self.assertNotIn("ssh_authorized_keys", user_entry)
                    self.assertNotIn("public_keys", data["meta_data"])

        # Plaintext target_user_password -> password_hash('sha512')
        plain_rendered = self._render_template(
            "ansible/roles/ironic/templates/configdrive.json.j2",
            host_name="node-01",
            var_overrides={
                "ironic_ssh_pubkey": "",
                "target_user_password_hash": "",
                "target_user_password": "ClaveTemporalTest123!",
                "target_ssh_pwauth": True,
            },
        )
        plain_ud = yaml.safe_load(json.loads(plain_rendered)["user_data"])
        self.assertIs(plain_ud["users"][0]["lock_passwd"], False)
        self.assertTrue(plain_ud["users"][0]["passwd"].startswith("$6$"))
        self.assertIs(plain_ud["ssh_pwauth"], True)

    def test_preseed_password_and_optional_ssh_key(self):
        with_pw = self._render_template(
            "ansible/roles/debian_netboot/templates/preseed.cfg.j2",
            var_overrides={
                "debian_netboot_mirror": "deb.debian.org",
                "node": {
                    "user": "debian",
                    "disk": "/dev/vda",
                    "password_hash": "$6$salt$preseedhash",
                    "ssh_pwauth": True,
                    "public_key": "",
                },
            },
        )
        self.assertIn("d-i passwd/user-password-crypted password $6$salt$preseedhash", with_pw)
        self.assertIn("PasswordAuthentication yes", with_pw)
        self.assertNotIn("authorized_keys", with_pw)

        with_key = self._render_template(
            "ansible/roles/debian_netboot/templates/preseed.cfg.j2",
            var_overrides={
                "debian_netboot_mirror": "deb.debian.org",
                "node": {
                    "user": "debian",
                    "disk": "/dev/vda",
                    "password_hash": "",
                    "ssh_pwauth": False,
                    "public_key": "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestKey netboot@prod",
                },
            },
        )
        self.assertIn("d-i passwd/user-password-crypted password !", with_key)
        self.assertIn("PasswordAuthentication no", with_key)
        self.assertIn("authorized_keys", with_key)
        self.assertIn("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestKey netboot@prod", with_key)

    def test_cloud_init_user_data_template_and_generate_configdrive_script(self):
        pw_hash = "$6$salt$cloudinithash"
        ud_pw = yaml.safe_load(
            self._render_template(
                "cloud-init/templates/user-data.j2",
                var_overrides={
                    "cluster_hostname": "node-01",
                    "provisioning_domain": "baremetal.local",
                    "admin_user": "debian",
                    "target_user_password_hash": pw_hash,
                    "target_ssh_pwauth": True,
                    "ssh_public_key": "",
                },
            )
        )
        self.assertNotIn("default", ud_pw["users"])
        self.assertIs(ud_pw["ssh_pwauth"], True)
        self.assertIs(ud_pw["users"][0]["lock_passwd"], False)
        self.assertEqual(ud_pw["users"][0]["passwd"], pw_hash)
        self.assertNotIn("ssh_authorized_keys", ud_pw["users"][0])

        ud_key = yaml.safe_load(
            self._render_template(
                "cloud-init/templates/user-data.j2",
                var_overrides={
                    "cluster_hostname": "node-01",
                    "provisioning_domain": "baremetal.local",
                    "admin_user": "debian",
                    "target_user_password_hash": "",
                    "target_ssh_pwauth": False,
                    "ssh_public_key": "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestKey standalone@prod",
                },
            )
        )
        self.assertIs(ud_key["ssh_pwauth"], False)
        self.assertIs(ud_key["users"][0]["lock_passwd"], True)
        self.assertNotIn("passwd", ud_key["users"][0])
        self.assertEqual(
            ud_key["users"][0]["ssh_authorized_keys"],
            ["ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestKey standalone@prod"],
        )

        # Execute generate_configdrive.sh in an isolated temporary repo copy
        test_node = f"qa-tmp-{os.getpid()}"
        fixture = tempfile.TemporaryDirectory()
        out_dir = Path(fixture.name) / "unpacked"
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                tmp_repo = Path(tmpdir) / "repo"
                script_dst = tmp_repo / "cloud-init/scripts/generate_configdrive.sh"
                script_dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(REPO_ROOT / "cloud-init/scripts/generate_configdrive.sh", script_dst)
                shutil.copytree(REPO_ROOT / "scripts", tmp_repo / "scripts")
                (tmp_repo / "inventory/prod/group_vars/all").mkdir(parents=True, exist_ok=True)
                shutil.copy2(
                    REPO_ROOT / "inventory/prod/group_vars/all/vars.yml",
                    tmp_repo / "inventory/prod/group_vars/all/vars.yml",
                )
                ctrl_row_8 = ",".join(
                    (REPO_ROOT / "inventory/nodes.example.csv").read_text(encoding="utf-8").splitlines()[1].split(",")[:8]
                )
                (tmp_repo / "inventory/nodes.csv").write_text(
                    "id,mac,hostname,ip,role,ram_gb,disk_gb,bmc_ip\n" +
                    ctrl_row_8 + "\n" +
                    f"n-qa,00:00:00:AA:BB:CC,{test_node},,pxe_target,4,30,\n",
                    encoding="utf-8",
                )
                fake_home = Path(tmpdir) / "home"
                fake_home.mkdir()

                # Seed an orphan file to ensure script cleans OUTPUT_DIR
                (out_dir / "openstack/latest").mkdir(parents=True, exist_ok=True)
                orphan_file = out_dir / "orphan.txt"
                orphan_file.write_text("stale", encoding="utf-8")

                env = os.environ.copy()
                env.update(
                    {
                        "TMPDIR": fixture.name,
                        "HOME": str(fake_home),
                        "IGNORE_LOCAL_GROUP_VARS": "1",
                        "PROVISIONING_DOMAIN": "baremetal.local",
                        "TARGET_USER_PASSWORD_HASH": pw_hash,
                        "TARGET_USER_PASSWORD": "",
                        "SSH_PWAUTH": "true",
                        "SSH_PUB_KEY": "",
                    }
                )
                res = subprocess.run(
                    ["bash", str(script_dst), test_node],
                    env=env,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(res.returncode, 0, msg=res.stderr + res.stdout)
                iso_path = Path(res.stdout.strip().split(": ")[-1])
                self.assertEqual(iso_path.parent.stat().st_mode & 0o777, 0o700)
                self.assertFalse((iso_path.parent / "data").exists())
                subprocess.run(["xorriso", "-osirrox", "on", "-indev", str(iso_path), "-extract", "/", str(out_dir)],
                               check=True, capture_output=True)
                self.assertTrue(orphan_file.exists())
                self.assertTrue(iso_path.is_file() and iso_path.stat().st_size > 0)

                meta = json.loads((out_dir / "openstack/latest/meta_data.json").read_text(encoding="utf-8"))
                self.assertEqual(meta["name"], test_node)
                self.assertEqual(meta["hostname"], f"{test_node}.baremetal.local")
                self.assertNotIn("public_keys", meta)

                net = json.loads((out_dir / "openstack/latest/network_data.json").read_text(encoding="utf-8"))
                self.assertEqual(net["links"][0]["ethernet_mac_address"], "00:00:00:aa:bb:cc")
                self.assertEqual(net["networks"][0]["type"], "ipv4_dhcp")

                ud_text = (out_dir / "openstack/latest/user_data").read_text(encoding="utf-8")
                self.assertTrue(ud_text.startswith("#cloud-config\n"))
                ud_parsed = yaml.safe_load(ud_text)
                self.assertNotIn("default", ud_parsed["users"])
                self.assertIs(ud_parsed["ssh_pwauth"], True)
                self.assertIs(ud_parsed["users"][0]["lock_passwd"], False)
                self.assertEqual(ud_parsed["users"][0]["passwd"], pw_hash)

                # Reject SSH_PWAUTH=true without password
                env["TARGET_USER_PASSWORD_HASH"] = ""
                bad_pwauth = subprocess.run(
                    ["bash", str(script_dst), test_node],
                    env=env,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertNotEqual(bad_pwauth.returncode, 0)
        finally:
            fixture.cleanup()

    # 3. Dirección MAC y portabilidad
    def test_mac_lowercase_prefix_six_octets_and_controller_exclusion(self):
        upper_mac = "52:54:00:AB:CD:EF"
        lower_mac = "52:54:00:ab:cd:ef"
        overrides = {"node-01": {"mac": upper_mac}}
        common_vars = {"ironic_ssh_pubkey": "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestKey test@prod"}

        dnsmasq_out = self._render_template(
            "ansible/roles/pxe_controller/templates/dnsmasq.conf.j2",
            host_name="node-03",
            var_overrides=common_vars,
            hostvar_overrides=overrides,
        )
        self.assertIn(f"dhcp-host={lower_mac},", dnsmasq_out)
        self.assertNotIn(upper_mac, dnsmasq_out)

        baremetal_out = yaml.safe_load(
            self._render_template(
                "ansible/roles/ironic/templates/baremetal.yaml.j2",
                host_name="node-03",
                var_overrides=common_vars,
                hostvar_overrides=overrides,
            )
        )
        node_01 = next(n for n in baremetal_out["nodes"] if n["name"] == "node-01")
        self.assertEqual(node_01["ports"][0]["address"], lower_mac)

        cfg_out = json.loads(
            self._render_template(
                "ansible/roles/ironic/templates/configdrive.json.j2",
                host_name="node-01",
                var_overrides=common_vars,
                hostvar_overrides=overrides,
            )
        )
        self.assertEqual(cfg_out["network_data"]["links"][0]["ethernet_mac_address"], lower_mac)

        ci_net = yaml.safe_load(
            self._render_template(
                "cloud-init/templates/network-config.j2",
                var_overrides={"node_mac": upper_mac, "node_ip": "10.200.29.10"},
            )
        )
        self.assertEqual(ci_net["ethernets"]["eth0"]["match"]["macaddress"], lower_mac)

        for inv_rel in ("inventory/prod/hosts.yml",):
            _, inventory, variable_manager, _ = self._load_inventory(inv_rel)
            ctrl_host = inventory.groups["pxe_controller"].get_hosts()[0]
            ctrl_vars = variable_manager.get_vars(host=ctrl_host, include_hostvars=False)
            octets = ctrl_vars["pxe_allowed_mac_prefix"].split(":")
            self.assertEqual(len(octets), 6)

            dnsmasq_inv = self._render_template(
                "ansible/roles/pxe_controller/templates/dnsmasq.conf.j2",
                inventory_rel=inv_rel,
                host_name=ctrl_host.name,
            )
            self.assertNotIn(ctrl_vars["mac"].lower(), dnsmasq_inv)
            self.assertNotIn(ctrl_vars["cluster_hostname"], dnsmasq_inv)

            bm_inv = yaml.safe_load(
                self._render_template(
                    "ansible/roles/ironic/templates/baremetal.yaml.j2",
                    inventory_rel=inv_rel,
                    host_name=ctrl_host.name,
                )
            )
            self.assertNotIn(ctrl_vars["cluster_hostname"], [n["name"] for n in bm_inv["nodes"]])
            self.assertEqual(len(bm_inv["nodes"]), len(inventory.groups["pxe_targets"].get_hosts()))

    # 4. IP estática vs modo DHCP
    def test_static_ip_vs_dhcp_mode_across_templates(self):
        common_vars = {"ironic_ssh_pubkey": "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestKey test@prod"}

        # Static with gateway & DNS
        cfg_static = json.loads(
            self._render_template(
                "ansible/roles/ironic/templates/configdrive.json.j2",
                host_name="node-01",
                var_overrides=common_vars,
            )
        )
        net0 = cfg_static["network_data"]["networks"][0]
        self.assertEqual(net0["type"], "ipv4")
        self.assertEqual(net0["ip_address"], "10.200.29.10")
        self.assertEqual(net0["netmask"], "255.255.255.0")
        self.assertEqual(net0["routes"][0]["gateway"], "10.200.29.1")
        self.assertEqual(cfg_static["network_data"]["services"][0]["address"], "1.1.1.1")

        # Static without gateway & DNS
        cfg_static_minimal = json.loads(
            self._render_template(
                "ansible/roles/ironic/templates/configdrive.json.j2",
                host_name="node-01",
                var_overrides={**common_vars, "pxe_gateway": "", "pxe_dns": ""},
            )
        )
        self.assertNotIn("routes", cfg_static_minimal["network_data"]["networks"][0])
        self.assertNotIn("services", cfg_static_minimal["network_data"])

        # DHCP via ip_mode='dhcp' and via missing ansible_host/static_ip
        dhcp_overrides = {
            "node-01": {"ip_mode": "dhcp"},
            "node-02": {"ansible_host": UNSET, "static_ip": UNSET},
        }
        for target_host in ("node-01", "node-02"):
            cfg_dhcp = json.loads(
                self._render_template(
                    "ansible/roles/ironic/templates/configdrive.json.j2",
                    host_name=target_host,
                    var_overrides=common_vars,
                    hostvar_overrides=dhcp_overrides,
                )
            )
            net_dhcp = cfg_dhcp["network_data"]["networks"][0]
            self.assertEqual(net_dhcp["type"], "ipv4_dhcp")
            self.assertNotIn("ip_address", net_dhcp)
            self.assertNotIn("netmask", net_dhcp)

        dnsmasq_dhcp = self._render_template(
            "ansible/roles/pxe_controller/templates/dnsmasq.conf.j2",
            host_name="node-03",
            var_overrides=common_vars,
            hostvar_overrides=dhcp_overrides,
        )
        self.assertIn("dhcp-host=00:00:00:00:00:01,set:known,node-01,infinite", dnsmasq_dhcp)
        self.assertIn("dhcp-host=00:00:00:00:00:02,set:known,node-02,infinite", dnsmasq_dhcp)
        self.assertIn("dhcp-host=00:00:00:00:00:04,set:known,10.200.29.101,node-04,infinite", dnsmasq_dhcp)

        bm_dhcp = yaml.safe_load(
            self._render_template(
                "ansible/roles/ironic/templates/baremetal.yaml.j2",
                host_name="node-03",
                var_overrides=common_vars,
                hostvar_overrides=dhcp_overrides,
            )
        )
        bm_by_name = {n["name"]: n for n in bm_dhcp["nodes"]}
        self.assertNotIn("ipv4_address", bm_by_name["node-01"]["extra"])
        self.assertNotIn("ipv4_address", bm_by_name["node-02"]["extra"])
        self.assertEqual(bm_by_name["node-04"]["extra"]["ipv4_address"], "10.200.29.101")

        ci_net_dhcp = yaml.safe_load(
            self._render_template(
                "cloud-init/templates/network-config.j2",
                var_overrides={"node_mac": "52:54:00:11:22:01", "node_ip": "", "node_ip_mode": "dhcp"},
            )
        )
        self.assertIs(ci_net_dhcp["ethernets"]["eth0"]["dhcp4"], True)
        self.assertNotIn("addresses", ci_net_dhcp["ethernets"]["eth0"])

        ci_net_static_no_gw = yaml.safe_load(
            self._render_template(
                "cloud-init/templates/network-config.j2",
                var_overrides={
                    "node_mac": "52:54:00:11:22:01",
                    "node_ip": "192.168.73.11",
                    "node_prefix": 25,
                    "gateway_ip": "",
                    "dns_ip": "",
                },
            )
        )
        self.assertEqual(ci_net_static_no_gw["ethernets"]["eth0"]["addresses"], ["192.168.73.11/25"])
        self.assertNotIn("routes", ci_net_static_no_gw["ethernets"]["eth0"])
        self.assertNotIn("nameservers", ci_net_static_no_gw["ethernets"]["eth0"])

    # 5. Datos de hardware y reglas técnicas de AGENTS.md
    def test_baremetal_hardware_defaults_root_device_and_agents_rules(self):
        hw_overrides = {
            "node-01": {"cpus": UNSET, "ram_gb": UNSET, "disk_gb": UNSET, "boot_mode": UNSET},
            "node-02": {"root_device": {"name": "/dev/nvme0n1"}},
        }
        bm = yaml.safe_load(
            self._render_template(
                "ansible/roles/ironic/templates/baremetal.yaml.j2",
                host_name="node-03",
                hostvar_overrides=hw_overrides,
            )
        )
        bm_by_name = {n["name"]: n for n in bm["nodes"]}
        n1_props = bm_by_name["node-01"]["properties"]
        self.assertEqual(n1_props["cpus"], 2)
        self.assertGreaterEqual(n1_props["memory_mb"], 4096)
        self.assertGreaterEqual(n1_props["local_gb"], 20)
        self.assertEqual(n1_props["capabilities"], "boot_mode:uefi")
        self.assertNotIn("root_device", n1_props)
        self.assertEqual(bm_by_name["node-02"]["properties"]["root_device"], {"name": "/dev/nvme0n1"})

        for inv_rel in ("inventory/prod/hosts.yml",):
            bm_inv = yaml.safe_load(
                self._render_template(
                    "ansible/roles/ironic/templates/baremetal.yaml.j2",
                    inventory_rel=inv_rel,
                    host_name="node-03",
                )
            )
            for node in bm_inv["nodes"]:
                self.assertGreaterEqual(node["properties"]["memory_mb"], 4096)
                self.assertGreaterEqual(node["properties"]["local_gb"], 20)
                self.assertIn("boot_mode:uefi", node["properties"]["capabilities"])

        svc_rendered = self._render_template(
            "ansible/roles/ironic/templates/ironic-conductor.service.j2",
            host_name="node-03",
        )
        self.assertIn("-v /srv/ironic:/shared:rw", svc_rendered)

    # 6. Coherencia operativa (Makefile y compilar-ipxe-custom.sh)
    def test_makefile_and_ipxe_compile_script_coherence(self):
        make_help = subprocess.run(
            ["make", "-n", "help"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(make_help.returncode, 0, msg=make_help.stderr)

        make_netboot = subprocess.run(
            ["make", "-n", "netboot"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(make_netboot.returncode, 0, msg=make_netboot.stderr)
        self.assertIn("-e debian_netboot_controller=", make_netboot.stdout)

        ipxe_help = subprocess.run(
            ["bash", "network/ipxe/compilar-ipxe-custom.sh", "--help"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(ipxe_help.returncode, 0, msg=ipxe_help.stderr)
        self.assertIn("Uso:", ipxe_help.stdout)

    # 7. Regresión BUG-1 y BUG-2 (debian_netboot: _pw_hash sin null y precedencia de debian_netboot_ssh_pwauth)
    def test_regression_bug1_bug2_debian_netboot_pw_hash_and_ssh_pwauth(self):
        defaults = yaml.safe_load(
            (REPO_ROOT / "ansible/roles/debian_netboot/defaults/main.yml").read_text(encoding="utf-8")
        )
        self.assertIsNone(defaults["debian_netboot_ssh_pwauth"])

        tasks = yaml.safe_load(
            (REPO_ROOT / "ansible/roles/debian_netboot/tasks/main.yml").read_text(encoding="utf-8")
        )
        derive_task = next(
            t for t in tasks if t.get("name") == "Derivar las reservas, credenciales y cuentas desde el inventario"
        )
        validate_creds_task = next(
            t
            for t in tasks
            if t.get("name") == "Validar credenciales y coherencia de autenticación por contraseña en cada destino"
        )

        # Evaluate real role expressions with inventory/prod/hosts.yml (which sets target_ssh_pwauth: false)
        templar, base_vars = self._build_templar(
            inventory_rel="inventory/prod/hosts.yml",
            host_name="node-03",
            var_overrides={
                **defaults,
                "debian_netboot_public_key": "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestKey a@b",
                "debian_netboot_ssh_pwauth": True,
                "item": {
                    "key": "node-01",
                    "value": {
                        "disk": "/dev/sda",
                        "password": "TestPassword123!",
                    },
                },
            },
        )
        pw_hash_rendered = templar.template(trust_as_template(derive_task["vars"]["_pw_hash"]))
        ssh_pwauth_rendered = templar.template(trust_as_template(derive_task["vars"]["_ssh_pwauth"]))
        self.assertTrue(str(pw_hash_rendered).startswith("$6$"))
        self.assertIs(ssh_pwauth_rendered, True)

        # BUG-1: without any password, _pw_hash must render as "" (never None)
        templar_no_pw, _ = self._build_templar(
            inventory_rel="inventory/prod/hosts.yml",
            host_name="node-03",
            var_overrides={
                **defaults,
                "debian_netboot_public_key": "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestKey a@b",
                "item": {
                    "key": "node-01",
                    "value": {
                        "disk": "/dev/sda",
                        "ssh_pwauth": True,
                    },
                },
            },
        )
        empty_pw_hash = templar_no_pw.template(trust_as_template(derive_task["vars"]["_pw_hash"]))
        self.assertEqual(empty_pw_hash, "")
        self.assertIsNotNone(empty_pw_hash)

        # Verify assert expressions evaluate cleanly to bool without TypeError on NoneType
        templar_assert, _ = self._build_templar(
            inventory_rel="inventory/prod/hosts.yml",
            host_name="node-03",
            var_overrides={
                "item": {
                    "name": "node-01",
                    "public_key": "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestKey",
                    "password_hash": empty_pw_hash,
                    "ssh_pwauth": True,
                }
            },
        )
        checks = [
            templar_assert.template(trust_as_template("{{ " + expr + " }}"))
            for expr in validate_creds_task["ansible.builtin.assert"]["that"]
        ]
        self.assertEqual(checks, [True, False])

        # Real ansible-playbook --check execution confirms clean assert failure (not TypeError)
        ap_res = subprocess.run(
            [
                "ansible-playbook",
                "-i",
                str(self._clean_prod_hosts),
                "ansible/playbooks/20-provisioning/02_debian_netboot.yml",
                "-e",
                "debian_netboot_controller=node-03",
                "-e",
                "ansible_connection=local",
                "-e",
                "debian_netboot_interface=lo",
                "-e",
                "debian_netboot_address=10.200.29.30/24",
                "-e",
                "debian_netboot_gateway=10.200.29.1",
                "-e",
                "debian_netboot_dns=1.1.1.1",
                "-e",
                json.dumps(
                    {
                        "debian_netboot_targets": {
                            "node-01": {"disk": "/dev/sda", "disk_id": "nvme-test", "ssh_pwauth": True}
                        }
                    }
                ),
                "-e",
                'debian_netboot_public_key="ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestKey a@b"',
                "--check",
            ],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        combined = ap_res.stdout + ap_res.stderr
        self.assertNotEqual(ap_res.returncode, 0)
        self.assertIn("no permite ssh_pwauth=true sin contraseña", combined)
        self.assertNotIn("NoneType", combined)
        self.assertNotIn("TypeError", combined)

    # 8. Regresión BUG-3 (ip_mode en mayúsculas/espacios y static_ip: "" con fallback a ansible_host)
    def test_regression_bug3_ip_mode_case_and_empty_static_ip(self):
        common_vars = {"ironic_ssh_pubkey": "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestKey test@prod"}
        overrides = {
            "node-01": {"ip_mode": " STATIC ", "static_ip": ""},
            "node-02": {"ip_mode": " DHCP "},
        }

        dnsmasq_out = self._render_template(
            "ansible/roles/pxe_controller/templates/dnsmasq.conf.j2",
            host_name="node-03",
            var_overrides=common_vars,
            hostvar_overrides=overrides,
        )
        self.assertIn("dhcp-host=00:00:00:00:00:01,set:known,10.200.29.10,node-01,infinite", dnsmasq_out)
        self.assertIn("dhcp-host=00:00:00:00:00:02,set:known,node-02,infinite", dnsmasq_out)

        bm_out = yaml.safe_load(
            self._render_template(
                "ansible/roles/ironic/templates/baremetal.yaml.j2",
                host_name="node-03",
                var_overrides=common_vars,
                hostvar_overrides=overrides,
            )
        )
        bm_by_name = {n["name"]: n for n in bm_out["nodes"]}
        self.assertEqual(bm_by_name["node-01"]["extra"]["ipv4_address"], "10.200.29.10")
        self.assertNotIn("ipv4_address", bm_by_name["node-02"]["extra"])

        cfg_static = json.loads(
            self._render_template(
                "ansible/roles/ironic/templates/configdrive.json.j2",
                host_name="node-01",
                var_overrides=common_vars,
                hostvar_overrides=overrides,
            )
        )
        self.assertEqual(cfg_static["network_data"]["networks"][0]["type"], "ipv4")
        self.assertEqual(cfg_static["network_data"]["networks"][0]["ip_address"], "10.200.29.10")

        cfg_dhcp = json.loads(
            self._render_template(
                "ansible/roles/ironic/templates/configdrive.json.j2",
                host_name="node-02",
                var_overrides=common_vars,
                hostvar_overrides=overrides,
            )
        )
        self.assertEqual(cfg_dhcp["network_data"]["networks"][0]["type"], "ipv4_dhcp")

        # debian_netboot/tasks/main.yml normalization & static_ip="" fallback
        tasks = yaml.safe_load(
            (REPO_ROOT / "ansible/roles/debian_netboot/tasks/main.yml").read_text(encoding="utf-8")
        )
        validate_targets_task = next(
            t
            for t in tasks
            if t.get("name") == "Validar los destinos elegidos, IP estática obligatoria, hostname RFC 1123 y MAC de inventario"
        )
        templar_nb, _ = self._build_templar(
            inventory_rel="inventory/prod/hosts.yml",
            host_name="node-03",
            hostvar_overrides=overrides,
            var_overrides={
                "item": {"key": "node-02", "value": {"disk": "/dev/sda"}},
            },
        )
        nb_ip_mode = templar_nb.template(trust_as_template(validate_targets_task["vars"]["_target_ip_mode"]))
        self.assertEqual(nb_ip_mode, "dhcp")

        templar_nb_static, _ = self._build_templar(
            inventory_rel="inventory/prod/hosts.yml",
            host_name="node-03",
            hostvar_overrides=overrides,
            var_overrides={
                "item": {"key": "node-01", "value": {"disk": "/dev/sda"}},
            },
        )
        nb_ip = templar_nb_static.template(trust_as_template(validate_targets_task["vars"]["_target_ip"]))
        self.assertEqual(nb_ip, "10.200.29.10")

    # 9. Regresión BUG-4 (comillas simples/dobles y backslashes en user-data.j2 y generate_configdrive.sh)
    def test_regression_bug4_quotes_and_backslashes_in_cloud_init(self):
        weird_hash = r"$6$we'ird\salt$ha'sh"
        weird_key = r'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestKey user "quoted" \ comment'

        ud_rendered = self._render_template(
            "cloud-init/templates/user-data.j2",
            var_overrides={
                "cluster_hostname": "node-01",
                "provisioning_domain": "baremetal.local",
                "admin_user": "debian",
                "target_user_password_hash": weird_hash,
                "target_ssh_pwauth": True,
                "ssh_public_key": weird_key,
            },
        )
        ud_parsed = yaml.safe_load(ud_rendered)
        self.assertEqual(ud_parsed["users"][0]["passwd"], weird_hash)
        self.assertEqual(ud_parsed["users"][0]["ssh_authorized_keys"], [weird_key])

        test_node = f"qa-bug4-{os.getpid()}"
        fixture = tempfile.TemporaryDirectory()
        out_dir = Path(fixture.name) / "unpacked"
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                tmp_repo = Path(tmpdir) / "repo"
                script_dst = tmp_repo / "cloud-init/scripts/generate_configdrive.sh"
                script_dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(REPO_ROOT / "cloud-init/scripts/generate_configdrive.sh", script_dst)
                shutil.copytree(REPO_ROOT / "scripts", tmp_repo / "scripts")
                (tmp_repo / "inventory/prod/group_vars/all").mkdir(parents=True, exist_ok=True)
                shutil.copy2(
                    REPO_ROOT / "inventory/prod/group_vars/all/vars.yml",
                    tmp_repo / "inventory/prod/group_vars/all/vars.yml",
                )
                ctrl_row_8 = ",".join(
                    (REPO_ROOT / "inventory/nodes.example.csv").read_text(encoding="utf-8").splitlines()[1].split(",")[:8]
                )
                (tmp_repo / "inventory/nodes.csv").write_text(
                    "id,mac,hostname,ip,role,ram_gb,disk_gb,bmc_ip\n" +
                    ctrl_row_8 + "\n" +
                    f"n-b4,00:00:00:AB:CD:EF,{test_node},10.200.29.55,pxe_target,4,30,\n",
                    encoding="utf-8",
                )
                fake_home = Path(tmpdir) / "home"
                fake_home.mkdir()

                env = os.environ.copy()
                env.update(
                    {
                        "TMPDIR": fixture.name,
                        "HOME": str(fake_home),
                        "IGNORE_LOCAL_GROUP_VARS": "1",
                        "PROVISIONING_DOMAIN": "baremetal.local",
                        "TARGET_USER_PASSWORD_HASH": weird_hash,
                        "TARGET_USER_PASSWORD": "",
                        "SSH_PWAUTH": "true",
                        "SSH_PUB_KEY": weird_key,
                    }
                )
                res = subprocess.run(
                    ["bash", str(script_dst), test_node],
                    env=env,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(res.returncode, 0, msg=res.stderr + res.stdout)
                iso_path = Path(res.stdout.strip().split(": ")[-1])
                self.assertEqual(iso_path.parent.stat().st_mode & 0o777, 0o700)
                self.assertFalse((iso_path.parent / "data").exists())
                subprocess.run(["xorriso", "-osirrox", "on", "-indev", str(iso_path), "-extract", "/", str(out_dir)],
                               check=True, capture_output=True)

                meta = json.loads((out_dir / "openstack/latest/meta_data.json").read_text(encoding="utf-8"))
                self.assertEqual(meta["public_keys"]["admin"], weird_key)

                ud_script = yaml.safe_load((out_dir / "openstack/latest/user_data").read_text(encoding="utf-8"))
                self.assertEqual(ud_script["users"][0]["passwd"], weird_hash)
                self.assertEqual(ud_script["users"][0]["ssh_authorized_keys"], [weird_key])
        finally:
            fixture.cleanup()


if __name__ == "__main__":
    unittest.main()
