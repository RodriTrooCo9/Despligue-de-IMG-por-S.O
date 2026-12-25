import configparser
import http.server
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
KOLLA_SYNC_SCRIPT = REPO_ROOT / "scripts" / "kolla" / "sync_kolla_from_csv.py"
BIOS_SCRIPT = REPO_ROOT / "scripts" / "kolla" / "configure_idrac_bios.py"
ENROLL_SCRIPT = REPO_ROOT / "scripts" / "kolla" / "enroll_nodes.sh"
PLACEHOLDER_RE = re.compile(r"<[A-Z0-9_]+>")


class TestKollaProvisioning(unittest.TestCase):
    def _run_kolla_sync(self, *args: str) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env["IGNORE_LOCAL_GROUP_VARS"] = "1"
        return subprocess.run(
            [sys.executable, str(KOLLA_SYNC_SCRIPT), *args],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_system_scope_is_limited_to_ironic(self):
        result = subprocess.run(
            ["bash", "-ec", """
            source scripts/kolla/system_scope.sh
            export OS_PROJECT_NAME=admin OS_TENANT_NAME=admin OS_PROJECT_DOMAIN_NAME=Default
            unset OS_SYSTEM_SCOPE
            kolla_system bash -ec 'test "$OS_SYSTEM_SCOPE" = all && test -z "$OS_PROJECT_NAME$OS_TENANT_NAME$OS_PROJECT_DOMAIN_NAME"'
            test "$OS_PROJECT_NAME" = admin
            test -z "$OS_SYSTEM_SCOPE"
            """],
            cwd=REPO_ROOT,
        )
        self.assertEqual(result.returncode, 0)

    def test_sync_rejects_stale_inputs_and_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            csv = out / "nodes.csv"
            csv.write_bytes((REPO_ROOT / "inventory/nodes.example.csv").read_bytes())
            env = out / "prod.env"
            env.touch()
            args = ["--csv", str(csv), "--env-file", str(env), "--output-dir", tmp]
            self.assertNotEqual(self._run_kolla_sync(*args, "--verify").returncode, 0)
            self.assertEqual(self._run_kolla_sync(*args).returncode, 0)
            self.assertEqual(self._run_kolla_sync(*args, "--verify").returncode, 0)
            for path in (csv, env, out / "nodes.json", out / "globals.yml", out / "multinode"):
                with self.subTest(path=path.name):
                    original = path.read_bytes()
                    path.write_bytes(original + b" ")
                    self.assertNotEqual(self._run_kolla_sync(*args, "--verify").returncode, 0)
                    path.write_bytes(original)
            self.assertNotEqual(self._run_kolla_sync(*args, "--profile", "full", "--verify").returncode, 0)

    # 1. Kolla sync desde inventory/nodes.example.csv hacia directorio temporal
    def test_kolla_sync_from_example_csv(self):
        example_csv = REPO_ROOT / "inventory/nodes.example.csv"
        self.assertTrue(example_csv.is_file())

        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = Path(tmpdir) / "kolla_out"
            res = self._run_kolla_sync(
                "--csv",
                str(example_csv),
                "--target",
                "prod",
                "--output-dir",
                str(out_dir),
            )
            self.assertEqual(res.returncode, 0, msg=res.stderr + res.stdout)

            multinode_path = out_dir / "multinode"
            globals_path = out_dir / "globals.yml"
            nodes_json_path = out_dir / "nodes.json"
            self.assertTrue(multinode_path.is_file())
            self.assertTrue(globals_path.is_file())
            self.assertTrue(nodes_json_path.is_file())

            # nodes.json debe tener permisos restrictivos 0600
            mode = stat.S_IMODE(nodes_json_path.stat().st_mode)
            self.assertEqual(mode, 0o600, f"nodes.json debe ser 0600, es {oct(mode)}")

            globals_data = yaml.safe_load(globals_path.read_text(encoding="utf-8"))
            self.assertEqual(globals_data["enable_keystone"], "yes")
            self.assertEqual(globals_data["enable_glance"], "yes")
            self.assertEqual(globals_data["enable_ironic"], "yes")
            self.assertEqual(globals_data["enable_mariadb"], "yes")
            self.assertEqual(globals_data["enable_rabbitmq"], "yes")
            # Perfil minimal y sin HAProxy/Keepalived por defecto
            self.assertEqual(globals_data["enable_nova"], "no")
            self.assertEqual(globals_data["enable_neutron"], "no")
            self.assertEqual(globals_data["enable_horizon"], "no")
            self.assertEqual(globals_data["enable_haproxy"], "no")
            self.assertEqual(globals_data["enable_keepalived"], "no")

            nodes_data = json.loads(nodes_json_path.read_text(encoding="utf-8"))
            self.assertEqual(nodes_data["profile"], "minimal")
            self.assertEqual(nodes_data["target"], "prod")
            self.assertEqual(len(nodes_data["nodes"]), 7)
            self.assertEqual(nodes_data["network"]["default_image"], "debian-13-amd64")

    # 2. Ningún archivo generado conserva placeholders <...>
    def test_kolla_generated_files_have_no_placeholders(self):
        example_csv = REPO_ROOT / "inventory/nodes.example.csv"
        forbidden_tokens = [
            "<REPO_PATH>",
            "<LAN_INTERFACE>",
            "<KOLLA_INTERNAL_VIP>",
            "<IRONIC_DHCP_RANGE_START>",
            "<IRONIC_DHCP_RANGE_END>",
            "<IP_CONTROLADOR>",
            "<USUARIO_SSH>",
        ]
        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = Path(tmpdir) / "kolla_out"
            res = self._run_kolla_sync(
                "--csv",
                str(example_csv),
                "--target",
                "prod",
                "--output-dir",
                str(out_dir),
            )
            self.assertEqual(res.returncode, 0, msg=res.stderr + res.stdout)

            for fname in ("multinode", "globals.yml", "nodes.json"):
                content = (out_dir / fname).read_text(encoding="utf-8")
                self.assertEqual(
                    PLACEHOLDER_RE.findall(content),
                    [],
                    f"Quedaron placeholders sin resolver en {fname}",
                )
                for tok in forbidden_tokens:
                    self.assertNotIn(tok, content, f"Placeholder '{tok}' presente en {fname}")

    # 3. Exclusión de pxe_controller de baremetal targets e inclusión exclusiva en [control]
    def test_kolla_excludes_controller_from_baremetal_nodes(self):
        example_csv = REPO_ROOT / "inventory/nodes.example.csv"
        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = Path(tmpdir) / "kolla_out"
            res = self._run_kolla_sync(
                "--csv",
                str(example_csv),
                "--target",
                "prod",
                "--output-dir",
                str(out_dir),
            )
            self.assertEqual(res.returncode, 0, msg=res.stderr + res.stdout)

            multinode = (out_dir / "multinode").read_text(encoding="utf-8")
            self.assertIn("[control]", multinode)
            self.assertIn("pxe-controller", multinode)
            for target_name in ("node-01", "node-02", "node-04", "node-05", "node-06", "node-07", "node-08"):
                self.assertNotIn(target_name, multinode)

            nodes_data = json.loads((out_dir / "nodes.json").read_text(encoding="utf-8"))
            node_ids = {n["node_id"] for n in nodes_data["nodes"]}
            hostnames = {n["hostname"] for n in nodes_data["nodes"]}
            self.assertNotIn("node-03", node_ids)
            self.assertNotIn("pxe-controller", hostnames)

    # 4. Normalización MAC a minúsculas y cero contraseñas en texto plano
    def test_kolla_mac_lowercase_and_no_plaintext_password(self):
        secret_pw = "SuperClaveKolla2026!"
        csv_content = (
            "id,mac,hostname,ip,role,ram_gb,disk_gb,bmc_ip,cpus,boot_mode,root_device,user,mgmt_ip,password,image\n"
            "node-03,AA-BB-CC-00-00-03,pxe-controller,10.200.29.30,pxe_controller,8,60,,4,uefi,,debian,192.168.1.30,,\n"
            f"node-01,AA-BB-CC-00-00-01,srv-01,10.200.29.11,pxe_target,4,30,,2,uefi,serial=DISK-01,opsuser,,{secret_pw},debian-13-amd64\n"
            "node-02,AA:BB:CC:00:00:02,srv-02,dhcp,pxe_target,4,30,,2,uefi,,,,,\n"
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            csv_path = tmp / "nodes.csv"
            out_dir = tmp / "kolla_out"
            csv_path.write_text(csv_content, encoding="utf-8")

            res = self._run_kolla_sync(
                "--csv",
                str(csv_path),
                "--target",
                "prod",
                "--env-file",
                str(tmp / "nonexistent.env"),
                "--output-dir",
                str(out_dir),
            )
            self.assertEqual(res.returncode, 0, msg=res.stderr + res.stdout)

            for fname in ("multinode", "globals.yml", "nodes.json"):
                raw = (out_dir / fname).read_text(encoding="utf-8")
                self.assertNotIn(secret_pw, raw, f"Contraseña en texto plano filtrada en {fname}")

            nodes_data = json.loads((out_dir / "nodes.json").read_text(encoding="utf-8"))
            by_id = {n["node_id"]: n for n in nodes_data["nodes"]}
            self.assertEqual(by_id["node-01"]["mac"], "aa:bb:cc:00:00:01")
            self.assertEqual(by_id["node-02"]["mac"], "aa:bb:cc:00:00:02")
            self.assertTrue(by_id["node-01"]["password_hash"].startswith("$6$"))
            self.assertEqual(by_id["node-02"]["password_hash"], "")
            self.assertEqual(by_id["node-02"]["ip_mode"], "dhcp")

    # 5. Compatibilidad retroactiva de columna opcional image (8-col, 14-col y 15-col)
    def test_kolla_optional_image_column_backward_compat(self):
        csv_8col = (
            "id,mac,hostname,ip,role,ram_gb,disk_gb,bmc_ip\n"
            "node-03,00:00:00:00:00:03,pxe-controller,10.200.29.30,pxe_controller,6,40,\n"
            "node-01,00:00:00:00:00:01,node-01,10.200.29.11,pxe_target,4,30,\n"
        )
        csv_15col = (
            "id,mac,hostname,ip,role,ram_gb,disk_gb,bmc_ip,cpus,boot_mode,root_device,user,mgmt_ip,password,image\n"
            "node-03,00:00:00:00:00:03,pxe-controller,10.200.29.30,pxe_controller,6,40,,2,uefi,,,192.168.1.30,,\n"
            "node-01,00:00:00:00:00:01,node-01,10.200.29.11,pxe_target,4,30,,2,uefi,,,,,ubuntu-24.04-amd64\n"
            "node-02,00:00:00:00:00:02,node-02,10.200.29.12,pxe_target,4,30,,2,uefi,,,,,,\n"
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            for label, content, expected in [
                ("8col", csv_8col, {"node-01": "debian-13-amd64"}),
                ("15col", csv_15col, {"node-01": "ubuntu-24.04-amd64", "node-02": "debian-13-amd64"}),
            ]:
                with self.subTest(case=label):
                    csv_path = tmp / f"{label}.csv"
                    out_dir = tmp / f"out_{label}"
                    csv_path.write_text(content, encoding="utf-8")
                    res = self._run_kolla_sync(
                        "--csv",
                        str(csv_path),
                        "--target",
                        "prod",
                        "--env-file",
                        str(tmp / "missing.env"),
                        "--output-dir",
                        str(out_dir),
                    )
                    self.assertEqual(res.returncode, 0, msg=res.stderr + res.stdout)
                    nodes = json.loads((out_dir / "nodes.json").read_text(encoding="utf-8"))["nodes"]
                    got = {n["node_id"]: n["image"] for n in nodes}
                    self.assertEqual(got, expected)

    # 6. .gitignore protege secretos, inventarios reales y artefactos generados de Kolla
    def test_gitignore_protects_kolla_secrets_and_generated(self):
        gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
        for required_rule in [
            "inventory/nodes.csv",
            "!inventory/nodes.example.csv",
            "openstack/secrets/*",
            "!openstack/secrets/*.example*",
            "!openstack/secrets/README.md",
            "openstack/inventory/*",
            "!openstack/inventory/*.example",
            "openstack/generated/*",
            "!openstack/generated/.gitkeep",
        ]:
            self.assertIn(required_rule, gitignore, f"Falta regla '{required_rule}' en .gitignore")

    # 7. Preflight conflict guard de deploy_kolla.sh valida servicios, Podman y puertos
    def test_kolla_preflight_guard_checks_conflicting_services_and_ports(self):
        deploy_script = (REPO_ROOT / "scripts/kolla/deploy_kolla.sh").read_text(encoding="utf-8")
        for unit in [
            "dnsmasq.service",
            "nginx.service",
            "ironic-conductor.service",
            "debian-netboot-dhcp.service",
            "debian-netboot-http.service",
        ]:
            self.assertIn(unit, deploy_script, f"deploy_kolla.sh debe auditar {unit}")

        for token in [
            "podman ps",
            "ironic-conductor",
            "CHANGEME_",
            "sport = :67",
            "sport = :69",
            "sport = :5000",
            "sport = :6385",
            "sport = :8089",
            "sport = :9292",
            "systemctl disable --now",
        ]:
            self.assertIn(token, deploy_script, f"deploy_kolla.sh debe incluir guarda '{token}'")

    # 8. Opciones 1 y 2 mantienen intactas sus guardas de coexistencia
    def test_existing_options_retain_coexistence_guards(self):
        pxe_tasks = (REPO_ROOT / "ansible/roles/pxe_controller/tasks/main.yml").read_text(encoding="utf-8")
        self.assertIn("name=ironic_dnsmasq", pxe_tasks)

        ironic_tasks = (REPO_ROOT / "ansible/roles/ironic/tasks/main.yml").read_text(encoding="utf-8")
        self.assertIn("name=ironic_conductor", ironic_tasks)

        netboot_tasks = (REPO_ROOT / "ansible/roles/debian_netboot/tasks/main.yml").read_text(encoding="utf-8")
        self.assertIn("sport = :67 or sport = :69", netboot_tasks)

    # 9. Makefile targets kolla-* en dry-run sin invocar targets de Opción 1 ni Opción 2
    def test_kolla_makefile_targets_dry_run(self):
        kolla_targets = [
            "kolla-sync",
            "kolla-deploy",
            "kolla-images",
            "kolla-enroll",
            "kolla-deploy-os",
            "kolla-all",
        ]
        res = subprocess.run(
            ["make", "-n", *kolla_targets],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res.returncode, 0, msg=res.stderr + res.stdout)
        for forbidden_playbook in [
            "01_pxe_controller.yml",
            "02_ironic_deploy.yml",
            "01_ironic_mass_deploy.yml",
            "02_debian_netboot.yml",
        ]:
            self.assertNotIn(forbidden_playbook, res.stdout)

    # 10. Archivos estáticos de Kolla (globals.yml, images.yml, ironic.conf, glance.conf) son parseables
    def test_kolla_static_configs_parseable(self):
        globals_data = yaml.safe_load((REPO_ROOT / "openstack/globals.yml").read_text(encoding="utf-8"))
        self.assertIsInstance(globals_data, dict)
        self.assertEqual(globals_data["enable_glance"], "yes")
        self.assertEqual(globals_data["enable_ironic"], "yes")

        images_data = yaml.safe_load((REPO_ROOT / "openstack/images.yml").read_text(encoding="utf-8"))
        self.assertIsInstance(images_data, dict)
        self.assertIn("ipa_kernel", images_data)
        self.assertIn("ipa_initramfs", images_data)
        self.assertIn("os_images", images_data)
        self.assertIn(images_data["default_os_image"], images_data["os_images"])

        ironic_cfg = configparser.ConfigParser()
        ironic_cfg.read(REPO_ROOT / "openstack/config/ironic.conf", encoding="utf-8")
        self.assertEqual(ironic_cfg.get("conductor", "automated_clean"), "false")
        self.assertEqual(ironic_cfg.get("deploy", "default_boot_option"), "local")

        glance_cfg = configparser.ConfigParser()
        glance_cfg.read(REPO_ROOT / "openstack/config/glance.conf", encoding="utf-8")
        self.assertEqual(glance_cfg.get("glance_store", "default_store"), "file")

        # Verificar presencia de idrac / idrac-redfish en ironic.conf y globals.yml
        for opt in (
            "enabled_hardware_types",
            "enabled_power_interfaces",
            "enabled_management_interfaces",
            "enabled_boot_interfaces",
            "enabled_bios_interfaces",
            "enabled_raid_interfaces",
        ):
            val = ironic_cfg.get("DEFAULT", opt)
            self.assertIn("idrac", val, f"ironic.conf [{opt}] debe incluir soporte idrac")

        self.assertIn("idrac-redfish", ironic_cfg.get("DEFAULT", "enabled_power_interfaces"))
        self.assertIn("idrac-redfish", ironic_cfg.get("DEFAULT", "enabled_management_interfaces"))
        self.assertIn("idrac-redfish", ironic_cfg.get("DEFAULT", "enabled_bios_interfaces"))
        self.assertIn("idrac-redfish", ironic_cfg.get("DEFAULT", "enabled_raid_interfaces"))

        self.assertIn("idrac", globals_data["ironic_enabled_hardware_types"])
        self.assertIn("idrac-redfish", globals_data["ironic_enabled_power_interfaces"])
        self.assertIn("idrac-redfish", globals_data["ironic_enabled_management_interfaces"])
        self.assertIn("idrac-redfish", globals_data["ironic_enabled_bios_interfaces"])
        self.assertIn("idrac-redfish", globals_data["ironic_enabled_raid_interfaces"])

        # Perfil declarativo de BIOS Dell iDRAC parseable
        bios_profile = yaml.safe_load((REPO_ROOT / "openstack/idrac_bios_profile.yml").read_text(encoding="utf-8"))
        self.assertIsInstance(bios_profile, dict)
        attrs = bios_profile.get("attributes")
        self.assertIsInstance(attrs, dict)
        self.assertEqual(attrs.get("BootMode"), "Uefi")
        self.assertEqual(attrs.get("SecureBoot"), "Disabled")
        self.assertEqual(attrs.get("AcPwrRcvry"), "On")
        self.assertEqual(attrs.get("ProcVirtualization"), "Enabled")

    # 11. Validación CSV de driver, bmc_ip (IPv4 y URL) y bmc_system_id + compatibilidad 8/14/15 cols
    def test_csv_driver_bmc_ip_and_system_id_parsing_and_validation(self):
        csv_17col = (
            "id,mac,hostname,ip,role,ram_gb,disk_gb,bmc_ip,cpus,boot_mode,root_device,user,mgmt_ip,password,image,driver,bmc_system_id\n"
            "node-03,00:00:00:00:00:03,pxe-controller,10.200.29.30,pxe_controller,6,40,,2,uefi,,,192.168.1.30,,,,\n"
            "node-01,00:00:00:00:00:01,srv-manual,10.200.29.11,pxe_target,4,30,,2,uefi,,,,,debian-13-amd64,manual-management,\n"
            "node-02,00:00:00:00:00:02,srv-redfish,10.200.29.12,pxe_target,4,30,http://10.200.29.1:8000,2,uefi,,,,,debian-13-amd64,redfish,/redfish/v1/Systems/uuid-02\n"
            "node-04,00:00:00:00:00:04,srv-idrac,10.200.29.14,pxe_target,4,30,10.20.30.14,2,uefi,,,,,debian-13-amd64,idrac,/redfish/v1/Systems/System.Embedded.1\n"
            "node-05,00:00:00:00:00:05,srv-ipmi,10.200.29.15,pxe_target,4,30,10.20.30.15,2,uefi,,,,,debian-13-amd64,ipmi,\n"
        )
        csv_14col = (
            "id,mac,hostname,ip,role,ram_gb,disk_gb,bmc_ip,cpus,boot_mode,root_device,user,mgmt_ip,password\n"
            "node-03,00:00:00:00:00:03,pxe-controller,10.200.29.30,pxe_controller,6,40,,2,uefi,,,192.168.1.30,\n"
            "node-01,00:00:00:00:00:01,srv-14col,10.200.29.11,pxe_target,4,30,,2,uefi,,,,\n"
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            # 17 cols con todos los drivers
            csv_path = tmp / "nodes17.csv"
            out_dir = tmp / "out17"
            csv_path.write_text(csv_17col, encoding="utf-8")
            res = self._run_kolla_sync(
                "--csv", str(csv_path), "--target", "prod", "--env-file", str(tmp / "missing.env"), "--output-dir", str(out_dir)
            )
            self.assertEqual(res.returncode, 0, msg=res.stderr + res.stdout)
            nodes_data = json.loads((out_dir / "nodes.json").read_text(encoding="utf-8"))
            by_id = {n["node_id"]: n for n in nodes_data["nodes"]}
            self.assertEqual(by_id["node-01"]["driver"], "manual-management")
            self.assertEqual(by_id["node-02"]["driver"], "redfish")
            self.assertEqual(by_id["node-02"]["bmc_ip"], "http://10.200.29.1:8000")
            self.assertEqual(by_id["node-02"]["bmc_system_id"], "/redfish/v1/Systems/uuid-02")
            self.assertEqual(by_id["node-04"]["driver"], "idrac")
            self.assertEqual(by_id["node-04"]["bmc_ip"], "10.20.30.14")
            self.assertEqual(by_id["node-04"]["bmc_system_id"], "/redfish/v1/Systems/System.Embedded.1")
            self.assertEqual(by_id["node-05"]["driver"], "ipmi")
            self.assertEqual(by_id["node-05"]["bmc_ip"], "10.20.30.15")

            # Compatibilidad retroactiva 14 cols (sin image, driver ni bmc_system_id)
            csv14_path = tmp / "nodes14.csv"
            out14_dir = tmp / "out14"
            csv14_path.write_text(csv_14col, encoding="utf-8")
            res14 = self._run_kolla_sync(
                "--csv", str(csv14_path), "--target", "prod", "--env-file", str(tmp / "missing.env"), "--output-dir", str(out14_dir)
            )
            self.assertEqual(res14.returncode, 0, msg=res14.stderr + res14.stdout)
            nodes14 = json.loads((out14_dir / "nodes.json").read_text(encoding="utf-8"))["nodes"]
            self.assertEqual(nodes14[0]["driver"], "manual-management")
            self.assertEqual(nodes14[0]["bmc_system_id"], "")

            # Error cuando falta bmc_ip para redfish, idrac o ipmi
            for drv in ("redfish", "idrac", "ipmi"):
                with self.subTest(missing_bmc_for=drv):
                    bad_csv = (
                        "id,mac,hostname,ip,role,ram_gb,disk_gb,bmc_ip,driver\n"
                        "node-03,00:00:00:00:00:03,pxe-controller,10.200.29.30,pxe_controller,6,40,,\n"
                        f"node-01,00:00:00:00:00:01,srv-bad,10.200.29.11,pxe_target,4,30,,{drv}\n"
                    )
                    bad_path = tmp / f"bad_{drv}.csv"
                    bad_path.write_text(bad_csv, encoding="utf-8")
                    res_bad = self._run_kolla_sync(
                        "--csv", str(bad_path), "--target", "prod", "--env-file", str(tmp / "missing.env"), "--output-dir", str(tmp / f"out_bad_{drv}")
                    )
                    self.assertNotEqual(res_bad.returncode, 0, f"Debe fallar si driver={drv} y falta bmc_ip")
                    self.assertIn("bmc_ip", (res_bad.stderr + res_bad.stdout).lower())

    # 12. Mock HTTP local de configure_idrac_bios.py (Dell iDRAC check/apply y sushy-emulator 404)
    def test_configure_idrac_bios_live_http_mock(self):
        recorded: list[tuple[str, str, dict]] = []

        class MockRedfishHandler(http.server.BaseHTTPRequestHandler):
            mode = "idrac"

            def log_message(self, format, *args):  # noqa: A002
                pass

            def _send_json(self, code: int, payload: dict) -> None:
                body = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.mode == "sushy" and self.path.endswith("/Bios"):
                    self._send_json(404, {"error": {"message": "Not Found"}})
                    return
                if self.path == "/redfish/v1/Systems/System.Embedded.1/Bios":
                    self._send_json(
                        200,
                        {
                            "@odata.id": "/redfish/v1/Systems/System.Embedded.1/Bios",
                            "@Redfish.Settings": {
                                "SettingsObject": {"@odata.id": "/redfish/v1/Systems/System.Embedded.1/Bios/Settings"}
                            },
                            "Attributes": {
                                "BootMode": "Uefi",
                                "SecureBoot": "Enabled",
                                "AcPwrRcvry": "On",
                                "ProcVirtualization": "Enabled",
                                "EmbSata": "AhciMode",
                            },
                        },
                    )
                    return
                if self.path == "/redfish/v1/Managers/iDRAC.Embedded.1/Jobs":
                    self._send_json(200, {"Members": []})
                    return
                self._send_json(404, {"error": "unknown"})

            def do_PATCH(self):
                length = int(self.headers.get("Content-Length", "0"))
                data = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
                recorded.append(("PATCH", self.path, data))
                self._send_json(200, {"status": "ok"})

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                data = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
                recorded.append(("POST", self.path, data))
                self._send_json(202, {"Id": "JID_123456"})

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), MockRedfishHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                tmp = Path(tmpdir)
                nodes_json = tmp / "nodes.json"
                nodes_json.write_text(
                    json.dumps(
                        {
                            "network": {"redfish_verify_ca": False},
                            "nodes": [
                                {
                                    "node_id": "node-04",
                                    "hostname": "dell-srv-04",
                                    "driver": "idrac",
                                    "bmc_ip": f"http://127.0.0.1:{port}",
                                    "bmc_system_id": "/redfish/v1/Systems/System.Embedded.1",
                                }
                            ],
                        }
                    ),
                    encoding="utf-8",
                )
                env_file = tmp / "test.env"
                env_file.write_text("BMC_USERNAME=root\nBMC_PASSWORD=calvin\nREDFISH_VERIFY_CA=false\n", encoding="utf-8")

                # Caso (a1): Dell iDRAC --check reporta DIFF sin enviar PATCH ni POST
                MockRedfishHandler.mode = "idrac"
                recorded.clear()
                res_check = subprocess.run(
                    [
                        sys.executable,
                        str(BIOS_SCRIPT),
                        "--nodes-json",
                        str(nodes_json),
                        "--env-file",
                        str(env_file),
                        "--check",
                    ],
                    cwd=REPO_ROOT,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(res_check.returncode, 0, msg=res_check.stderr + res_check.stdout)
                self.assertIn("[DIFF]", res_check.stdout)
                self.assertIn("SecureBoot", res_check.stdout)
                self.assertEqual(recorded, [], "--check no debe enviar PATCH ni POST")

                # Caso (a2): Dell iDRAC apply envía PATCH .../Bios/Settings + POST .../Jobs
                recorded.clear()
                res_apply = subprocess.run(
                    [
                        sys.executable,
                        str(BIOS_SCRIPT),
                        "--nodes-json",
                        str(nodes_json),
                        "--env-file",
                        str(env_file),
                    ],
                    cwd=REPO_ROOT,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(res_apply.returncode, 0, msg=res_apply.stderr + res_apply.stdout)
                self.assertIn("[APPLY]", res_apply.stdout)
                self.assertIn("[JOB]", res_apply.stdout)
                self.assertEqual(len(recorded), 2)
                self.assertEqual(recorded[0][0], "PATCH")
                self.assertEqual(recorded[0][1], "/redfish/v1/Systems/System.Embedded.1/Bios/Settings")
                self.assertEqual(recorded[0][2], {"Attributes": {"SecureBoot": "Disabled"}})
                self.assertEqual(recorded[1][0], "POST")
                self.assertEqual(recorded[1][1], "/redfish/v1/Managers/iDRAC.Embedded.1/Jobs")
                self.assertEqual(
                    recorded[1][2],
                    {"TargetSettingsURI": "/redfish/v1/Systems/System.Embedded.1/Bios/Settings"},
                )

                # Caso (b): sushy-emulator devolviendo 404 en /Bios -> exit 0 con [SKIP]
                MockRedfishHandler.mode = "sushy"
                recorded.clear()
                res_skip = subprocess.run(
                    [
                        sys.executable,
                        str(BIOS_SCRIPT),
                        "--nodes-json",
                        str(nodes_json),
                        "--env-file",
                        str(env_file),
                        "--check",
                    ],
                    cwd=REPO_ROOT,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(res_skip.returncode, 0, msg=res_skip.stderr + res_skip.stdout)
                self.assertIn("[SKIP]", res_skip.stdout)
                self.assertEqual(recorded, [])
        finally:
            server.shutdown()
            server.server_close()

    # 13. Validación estática/sintaxis de enroll_nodes.sh y dry-run de kolla-bios-check / kolla-bios
    def test_enroll_nodes_and_bios_make_targets(self):
        res_bash = subprocess.run(
            ["bash", "-n", str(ENROLL_SCRIPT)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res_bash.returncode, 0, msg=res_bash.stderr)

        enroll_text = ENROLL_SCRIPT.read_text(encoding="utf-8")
        for token in (
            "BMC_USERNAME",
            "BMC_PASSWORD",
            "REDFISH_VERIFY_CA",
            "REDFISH_ALLOW_ANONYMOUS",
            "--power-interface idrac-redfish",
            "--management-interface idrac-redfish",
            "--bios-interface idrac-redfish",
            "--power-interface redfish",
            "--management-interface redfish",
            "--power-interface ipmitool",
            "redfish_system_id=",
        ):
            self.assertIn(token, enroll_text, f"enroll_nodes.sh debe contener '{token}'")

        res_make = subprocess.run(
            ["make", "-n", "kolla-bios-check", "kolla-bios"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res_make.returncode, 0, msg=res_make.stderr + res_make.stdout)
        self.assertIn("configure_idrac_bios.py", res_make.stdout)
        self.assertIn("--check", res_make.stdout)


if __name__ == "__main__":
    unittest.main()
