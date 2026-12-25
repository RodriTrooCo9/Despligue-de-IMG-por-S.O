import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml
from ansible.inventory.manager import InventoryManager
from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar, trust_as_template
from ansible.vars.manager import VariableManager

REPO_ROOT = Path(__file__).resolve().parent.parent
SYNC_SCRIPT = REPO_ROOT / "scripts" / "sync_inventory_from_csv.py"


class TestCSVInventorySync(unittest.TestCase):
    def _run_sync(self, *args: str) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env["IGNORE_LOCAL_GROUP_VARS"] = "1"
        return subprocess.run(
            [sys.executable, str(SYNC_SCRIPT), *args],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_print_schema_and_check_example_csv(self):
        schema_res = self._run_sync("--print-schema")
        self.assertEqual(schema_res.returncode, 0, msg=schema_res.stderr)
        self.assertIn("inventory/nodes.csv", schema_res.stdout)
        self.assertIn("root_device", schema_res.stdout)
        self.assertIn("password", schema_res.stdout)

        example_csv = REPO_ROOT / "inventory/nodes.example.csv"
        self.assertTrue(example_csv.is_file(), "Debe existir inventory/nodes.example.csv")
        check_res = self._run_sync("--csv", str(example_csv), "--target", "prod", "--check")
        self.assertEqual(check_res.returncode, 0, msg=check_res.stderr)
        self.assertIn("[OK] CSV válido", check_res.stdout)

        gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("inventory/nodes.csv", gitignore)
        self.assertIn("!inventory/nodes.example.csv", gitignore)

    def test_sync_real_csv_loads_in_ansible_and_renders_templates(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            out_path = Path(tmpdir) / "hosts.yml"
            # Usar siempre la plantilla versionada (inventory/nodes.csv está ignorado por Git
            # y puede contener MACs/IPs personalizadas del entorno local del usuario).
            source_csv = REPO_ROOT / "inventory/nodes.example.csv"
            res = self._run_sync(
                "--csv",
                str(source_csv),
                "--target",
                "prod",
                "--output",
                str(out_path),
            )
            self.assertEqual(res.returncode, 0, msg=res.stderr + res.stdout)
            self.assertTrue(out_path.is_file())

            parsed = yaml.safe_load(out_path.read_text(encoding="utf-8"))
            ctrl_hosts = parsed["all"]["children"]["baremetal"]["children"]["pxe_controller"]["hosts"]
            target_hosts = parsed["all"]["children"]["baremetal"]["children"]["pxe_targets"]["hosts"]
            self.assertIn("node-03", ctrl_hosts)
            self.assertEqual(len(target_hosts), 7)
            self.assertEqual(target_hosts["node-01"]["ansible_host"], "10.200.29.10")
            self.assertEqual(target_hosts["node-01"]["mac"], "00:00:00:00:00:01")

            loader = DataLoader()
            inv = InventoryManager(loader=loader, sources=[str(out_path)])
            self.assertIn("node-03", [h.name for h in inv.groups["pxe_controller"].get_hosts()])
            self.assertEqual(len(inv.groups["pxe_targets"].get_hosts()), 7)

    def test_mixed_static_dhcp_excel_bom_crlf_and_optional_columns(self):
        csv_content = (
            "\ufeff"
            "# Inventario exportado desde Excel\r\n"
            "id,mac,hostname,ip,role,ram_gb,disk_gb,bmc_ip,cpus,boot_mode,root_device,user,mgmt_ip\r\n"
            "node-03,AA-BB-CC-00-00-03,pxe-controller,10.200.29.30,pxe_controller,16,128,10.200.29.203,4,uefi,,opsadmin,192.168.1.30\r\n"
            "node-01,AA:BB:CC:00:00:01,srv-01,10.200.29.11,pxe_target,8,128,,4,uefi,/dev/nvme0n1,sysuser,\r\n"
            "node-02,AA:BB:CC:00:00:02,srv-02,,pxe_target,8,64,,2,uefi,,,\r\n"
            "node-04,aa-bb-cc-00-00-04,srv-04,dhcp,pxe_target,4,30,,2,uefi,,,\r\n"
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_dir = Path(tmpdir)
            csv_path = tmp_dir / "nodes.csv"
            out_path = tmp_dir / "hosts.yml"
            csv_path.write_text(csv_content, encoding="utf-8")

            res = self._run_sync("--csv", str(csv_path), "--target", "prod", "--output", str(out_path))
            self.assertEqual(res.returncode, 0, msg=res.stderr + res.stdout)
            self.assertIn("1 IP fija, 2 DHCP", res.stdout)

            data = yaml.safe_load(out_path.read_text(encoding="utf-8"))
            ctrl = data["all"]["children"]["baremetal"]["children"]["pxe_controller"]["hosts"]["node-03"]
            targets = data["all"]["children"]["baremetal"]["children"]["pxe_targets"]["hosts"]

            self.assertEqual(ctrl["mac"], "aa:bb:cc:00:00:03")
            self.assertEqual(ctrl["ansible_user"], "opsadmin")
            self.assertEqual(ctrl["mgmt_ip"], "192.168.1.30")
            self.assertEqual(ctrl["bmc_ip"], "10.200.29.203")

            self.assertEqual(targets["node-01"]["ansible_host"], "10.200.29.11")
            self.assertEqual(targets["node-01"]["root_device"], {"name": "/dev/nvme0n1"})
            self.assertEqual(targets["node-01"]["ansible_user"], "sysuser")

            self.assertEqual(targets["node-02"]["ip_mode"], "dhcp")
            self.assertNotIn("ansible_host", targets["node-02"])
            self.assertEqual(targets["node-04"]["ip_mode"], "dhcp")
            self.assertNotIn("ansible_host", targets["node-04"])
            self.assertEqual(targets["node-04"]["mac"], "aa:bb:cc:00:00:04")

            # Verify templates render properly with the generated inventory
            loader = DataLoader()
            inv = InventoryManager(loader=loader, sources=[str(out_path)])
            vm = VariableManager(loader=loader, inventory=inv)
            plain_hostvars = {
                h_name: dict(vm.get_vars(host=inv.get_host(h_name), include_hostvars=False))
                for h_name in inv.hosts
            }
            base_vars = {
                **plain_hostvars["node-03"],
                "hostvars": plain_hostvars,
                "pxe_iface": "enp2s0",
                "pxe_ip": "10.200.29.30",
                "pxe_allowed_mac_prefix": "aa:bb:cc:*:*:*",
                "pxe_gateway": "10.200.29.1",
                "pxe_dns": "1.1.1.1",
                "pxe_netmask": "255.255.255.0",
                "dhcp_range_start": "10.200.29.150",
                "dhcp_range_end": "10.200.29.199",
                "dhcp_lease_time": "1h",
                "ironic_storage_root": "/srv/ironic",
                "pxe_httpboot_port": 8089,
            }
            templar = Templar(loader=loader, variables=base_vars)
            dnsmasq_tpl = (REPO_ROOT / "ansible/roles/pxe_controller/templates/dnsmasq.conf.j2").read_text(
                encoding="utf-8"
            )
            dnsmasq_out = templar.template(trust_as_template(dnsmasq_tpl))
            self.assertIn("dhcp-host=aa:bb:cc:00:00:01,set:known,10.200.29.11,srv-01,infinite", dnsmasq_out)
            self.assertIn("dhcp-host=aa:bb:cc:00:00:02,set:known,srv-02,infinite", dnsmasq_out)
            self.assertIn("dhcp-host=aa:bb:cc:00:00:04,set:known,srv-04,infinite", dnsmasq_out)
            self.assertNotIn("aa:bb:cc:00:00:03", dnsmasq_out)

            # Check configdrive template for DHCP node
            cd_vars = {
                **plain_hostvars["node-02"],
                "ironic_ssh_pubkey": "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestKey test@prod",
                "provisioning_domain": "baremetal.local",
            }
            cd_tpl = (REPO_ROOT / "ansible/roles/ironic/templates/configdrive.json.j2").read_text(encoding="utf-8")
            cd_out = json.loads(Templar(loader=loader, variables=cd_vars).template(trust_as_template(cd_tpl)))
            self.assertEqual(cd_out["network_data"]["networks"][0]["type"], "ipv4_dhcp")

    def test_backward_compatibility_with_8_column_csv(self):
        csv_content = (
            "id,mac,hostname,ip,role,ram_gb,disk_gb,bmc_ip\n"
            "node-03,00:00:00:00:00:03,pxe-controller,10.200.29.30,pxe_controller,6,40,\n"
            "node-01,00:00:00:00:00:01,node-01,10.200.29.11,pxe_target,4,30,\n"
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "legacy8.csv"
            out_path = Path(tmpdir) / "hosts.yml"
            csv_path.write_text(csv_content, encoding="utf-8")

            res = self._run_sync("--csv", str(csv_path), "--output", str(out_path))
            self.assertEqual(res.returncode, 0, msg=res.stderr)
            self.assertTrue(out_path.is_file())

    def test_validation_rejects_invalid_rows_and_respects_allow_low_spec(self):
        bad_csv = (
            "id,mac,hostname,ip,role,ram_gb,disk_gb,bmc_ip\n"
            "node-03,00:00:00:00:00:03,pxe-controller,,pxe_controller,6,40,\n"
            "node-01,BAD-MAC,node-01,10.200.29.11,pxe_target,2,20,\n"
            "node-01,00:00:00:00:00:03,node-01,10.200.29.11,pxe_target,4,30,\n"
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "bad.csv"
            out_path = Path(tmpdir) / "hosts.yml"
            csv_path.write_text(bad_csv, encoding="utf-8")

            res = self._run_sync("--csv", str(csv_path), "--output", str(out_path))
            self.assertNotEqual(res.returncode, 0)
            self.assertFalse(out_path.exists())
            self.assertIn("requiere una IPv4 fija", res.stderr)
            self.assertIn("MAC inválida", res.stderr)
            self.assertIn("ram_gb=2", res.stderr)
            self.assertIn("disk_gb=20", res.stderr)
            self.assertIn("id duplicado", res.stderr)
            self.assertIn("mac duplicada", res.stderr)
            self.assertIn("ip duplicada", res.stderr)

            # Low-spec CSV accepted with --allow-low-spec
            low_spec_csv = (
                "id,mac,hostname,ip,role,ram_gb,disk_gb,bmc_ip\n"
                "node-03,00:00:00:00:00:03,pxe-controller,10.200.29.30,pxe_controller,4,30,\n"
                "node-01,00:00:00:00:00:01,node-01,10.200.29.11,pxe_target,2,20,\n"
            )
            low_csv_path = Path(tmpdir) / "low.csv"
            low_csv_path.write_text(low_spec_csv, encoding="utf-8")

            res_strict = self._run_sync("--csv", str(low_csv_path), "--output", str(out_path))
            self.assertNotEqual(res_strict.returncode, 0)

            res_allowed = self._run_sync("--csv", str(low_csv_path), "--output", str(out_path), "--allow-low-spec")
            self.assertEqual(res_allowed.returncode, 0, msg=res_allowed.stderr)
            self.assertTrue(out_path.is_file())

    def test_per_node_password_column_and_env_fallback(self):
        prehashed = "$6$testsalt$1234567890abcdef1234567890abcdef"
        env_hash = "$6$envsalt$abcdef1234567890abcdef1234567890"
        csv_content = (
            "id,mac,hostname,ip,role,ram_gb,disk_gb,bmc_ip,cpus,boot_mode,root_device,user,mgmt_ip,password\n"
            "node-03,00:00:00:00:00:03,pxe-controller,10.200.29.30,pxe_controller,6,40,,2,,,,192.168.1.30,\n"
            "node-01,00:00:00:00:00:01,pc-01,10.200.29.11,pxe_target,4,30,,2,uefi,,usuario1,,ClaveUnicaPc01!\n"
            f"node-02,00:00:00:00:00:02,pc-02,10.200.29.12,pxe_target,4,30,,2,uefi,,usuario2,,{prehashed}\n"
            "node-04,00:00:00:00:00:04,pc-04,10.200.29.13,pxe_target,4,30,,2,uefi,,,,\n"
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            csv_path = tmp / "nodes.csv"
            env_path = tmp / ".env"
            out_path = tmp / "hosts.yml"
            csv_path.write_text(csv_content, encoding="utf-8")
            env_path.write_text(f'TARGET_USER_PASSWORD_HASH="{env_hash}"\n', encoding="utf-8")

            res = self._run_sync(
                "--csv",
                str(csv_path),
                "--env-file",
                str(env_path),
                "--output",
                str(out_path),
            )
            self.assertEqual(res.returncode, 0, msg=res.stderr + res.stdout)

            raw_yaml = out_path.read_text(encoding="utf-8")
            self.assertNotIn("ClaveUnicaPc01!", raw_yaml, "Nunca debe guardarse la clave en texto plano en hosts.yml")

            data = yaml.safe_load(raw_yaml)
            targets = data["all"]["children"]["baremetal"]["children"]["pxe_targets"]["hosts"]
            self.assertTrue(targets["node-01"]["target_user_password_hash"].startswith("$6$"))
            self.assertEqual(targets["node-02"]["target_user_password_hash"], prehashed)
            self.assertEqual(targets["node-04"]["target_user_password_hash"], env_hash)

            # Without .env, empty password cell leaves target_user_password_hash unset on node-04
            out_no_env = tmp / "hosts_no_env.yml"
            res_no_env = self._run_sync(
                "--csv",
                str(csv_path),
                "--env-file",
                str(tmp / "missing.env"),
                "--output",
                str(out_no_env),
            )
            self.assertEqual(res_no_env.returncode, 0, msg=res_no_env.stderr)
            targets_no_env = yaml.safe_load(out_no_env.read_text(encoding="utf-8"))["all"]["children"]["baremetal"][
                "children"
            ]["pxe_targets"]["hosts"]
            self.assertNotIn("target_user_password_hash", targets_no_env["node-04"])


if __name__ == "__main__":
    unittest.main()
