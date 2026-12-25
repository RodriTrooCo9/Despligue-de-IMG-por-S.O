"""Offline contract tests. All management clients point to private stubs."""
import csv
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "inventory/nodes.example.csv"
GUARD = ROOT / "ansible/roles/ironic/files/fleet.py"

CLIENT = r'''#!/usr/bin/env python3
import json, os, sys, uuid
from pathlib import Path
root = Path(os.environ["FAKE"])
args = sys.argv[1:]
if args[0] == "baremetal":
    args = args[1:]
with (root/"calls").open("a") as f:
    print(*args, file=f)
nodes = json.loads((root/"nodes.json").read_text())["nodes"]
def uid(n):
    return str(uuid.uuid5(uuid.NAMESPACE_DNS, n["hostname"]))
def hint(n):
    if "hint" in n:
        return n["hint"]
    raw = n.get("root_device", "")
    if isinstance(raw, dict):
        return raw
    if "=" in raw:
        k, v = raw.split("=", 1)
        return {k: v}
    return {"name": raw or "/dev/sda"}
if args[:2] == ["image", "show"]:
    print("active" if args[-1]=="status" else "image-uuid")
    sys.exit()
if args[:2] == ["node","list"]:
    sys.exit()
node = next(n for n in nodes if uid(n) in args or n["hostname"] in args or n["mac"] in args)
if args[:3] == ["node","inventory","save"]:
    disks = json.loads(os.environ["DISKS"]) if "DISKS" in os.environ else [hint(node)]
    print(json.dumps({"inventory":{"disks":disks}}))
    sys.exit()
name = node["hostname"]
marker = root/name
state = "active" if marker.exists() else os.getenv("STATE","available")
if args[:2] == ["node","show"]:
    if args[-1] == "uuid":
        print(uid(node))
    elif args[-1] == "provision_state":
        print(state)
    else:
        print(json.dumps(dict(name=name, uuid=uid(node), maintenance=False, provision_state=state,
             properties={"root_device":hint(node)})))
elif args[:2] == ["port","list"]:
    address = "foreign" if name == os.getenv("FOREIGN") else node["mac"]
    print(json.dumps([{"address":address}]) if args[-1]=="json" else address)
elif args[:2] == ["node","deploy"]:
    config = json.loads(Path(args[-1]).read_text())
    assert config["meta_data"]["uuid"] == uid(node)
    marker.touch()
elif args[:2] != ["node","set"]:
    sys.exit(3)
'''


class Safety(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        python_bin = Path(sys.executable).parent
        self.env = dict(os.environ, PATH=f"{self.tmp}:{python_bin}:/usr/bin:/bin", FAKE=temp.name,
                        OS_CLOUD="fake", TARGET="prod", PILOT="", HOME=temp.name,
                        IGNORE_LOCAL_GROUP_VARS="1")
        for cmd in ("baremetal", "openstack"):
            self.stub(cmd, CLIENT)
        self.run_local("python3", "scripts/kolla/sync_kolla_from_csv.py", "--csv", EXAMPLE,
                       "--env-file", self.tmp/"no-env", "--output-dir", self.tmp)
        self.path = self.tmp/"nodes.json"
        self.data = json.loads(self.path.read_text())
        self.data["nodes"] = self.data["nodes"][:2]
        for node in self.data["nodes"]:
            node["ssh_pubkey"] = "ssh-ed25519 TEST"
        self.path.write_text(json.dumps(self.data))

    def stub(self, name, code):
        cmd = self.tmp/name
        cmd.write_text(code)
        cmd.chmod(0o700)

    def run_local(self, *cmd, success=True, stdin=None):
        res = subprocess.run(cmd, cwd=ROOT, env=self.env, text=True, input=stdin,
                             capture_output=True, timeout=60)
        self.assertEqual(res.returncode == 0, success, res.stdout + res.stderr)
        return res.stdout

    def test_environment_and_network(self):
        dry = self.run_local("make", "-n", "TARGET=prod", "deploy-all")
        self.assertEqual(dry.count("-i inventory/prod/"), 3)
        self.run_local("make", "-n", "TARGET=prod", "INVENTORY=inventory/other/hosts.yml",
                       "deploy-all", success=False)
        foreign_csv = self.tmp/"foreign.csv"
        foreign_csv.write_text(
            "id,mac,hostname,ip,role,ram_gb,disk_gb,bmc_ip\n"
            "node-03,00:00:00:00:00:03,pxe-controller,192.168.122.46,pxe_controller,8,64,\n"
            "node-01,00:00:00:00:00:01,node-01,192.168.73.11,pxe_target,4,30,\n"
        )
        for sync in ("scripts/sync_inventory_from_csv.py", "scripts/kolla/sync_kolla_from_csv.py"):
            self.run_local("python3", sync, "--target", "prod", "--csv", foreign_csv, "--check", success=False)

    def test_foreign_last_port_blocks_entire_batch(self):
        self.env["FOREIGN"] = self.data["nodes"][-1]["hostname"]
        self.run_local("scripts/kolla/deploy_os.sh", "--nodes-json", self.path, success=False)
        calls = (self.tmp/"calls").read_text()
        self.assertEqual(calls.count("port list"), 2)
        self.assertNotIn("node deploy", calls)
        self.assertNotIn("node set", calls)

    def test_kolla_pilot_and_wait(self):
        self.env["PILOT"] = self.data["nodes"][0]["node_id"]
        self.run_local("scripts/kolla/deploy_os.sh", "--nodes-json", self.path)
        calls = (self.tmp/"calls").read_text()
        self.assertEqual(calls.count("node deploy"), 1)
        self.assertNotIn(self.data["nodes"][1]["hostname"], calls)

    def test_production_disk_selection(self):
        self.data["target"] = self.env["TARGET"] = "prod"
        self.data["nodes"] = self.data["nodes"][:1]
        node = self.data["nodes"][0]
        node["root_device"] = "/dev/vda"
        self.run_local("python3", GUARD, success=False, stdin=json.dumps(self.data))
        node.update(root_device="serial=abc", hint={"serial":"abc"})
        self.path.write_text(json.dumps(self.data))
        for count in (0, 2, 1):
            self.env["DISKS"] = json.dumps([{"serial":"abc"}] * count)
            self.run_local("python3", GUARD, success=count == 1, stdin=json.dumps(self.data))

    def test_csv_quotes_and_invalid_path(self):
        rows = list(csv.reader(EXAMPLE.read_text().splitlines()))[:2]
        row = next(csv.reader([EXAMPLE.read_text().splitlines()[2]]))
        row[13] = "clave,con,comas"
        path = self.tmp/"input.csv"
        for name in (row[2], "../bad", ""):
            row[2] = name
            with path.open("w") as f:
                csv.writer(f).writerows(rows + [row])
            out = self.run_local("python3", "scripts/targets.py", "iso", path, row[0],
                                 success=name not in ("../bad", ""))
            if out:
                self.assertTrue(out.splitlines()[4].startswith("$6$"))

    def test_standalone_role_offline(self):
        # Copy the actual role into an unprivileged local play, changing only output locations.
        role = self.tmp/"roles/ironic"
        shutil.copytree(ROOT/"ansible/roles/ironic", role)
        task = role/"tasks/mass_deploy.yml"
        task.write_text(task.read_text().replace("/opt/ironic", str(self.tmp))
                        .replace("    owner: root\n    group: root\n", ""))
        image = self.tmp/"html/images/test.qcow2"
        image.parent.mkdir(parents=True)
        image.write_bytes(b"fixture")
        self.run_local("python3", "scripts/sync_inventory_from_csv.py", "--csv", EXAMPLE,
                       "--env-file", self.tmp/"none", "--output", self.tmp/"hosts.yml")
        cfg = yaml.safe_load((ROOT/"inventory/prod/group_vars/all/vars.yml").read_text())
        cfg.update(ansible_become=False, ansible_connection="local", ironic_ssh_pubkey="ssh-ed25519 TEST",
                   ironic_ssh_pubkey_file="", ironic_image_name=image.name, ironic_storage_root=str(self.tmp),
                   ironic_image_sha512=hashlib.sha512(image.read_bytes()).hexdigest())
        play = self.tmp/"local.yml"
        play.write_text(yaml.safe_dump([dict(hosts="pxe_controller", gather_facts=False, vars=cfg,
            tasks=[{"include_role": {"name": str(role), "tasks_from":"mass_deploy.yml"}}])]))
        self.env["FOREIGN"] = self.data["nodes"][1]["hostname"]
        self.env["PILOT"] = ",".join(n["node_id"] for n in self.data["nodes"])
        self.run_local("ansible-playbook", "-i", self.tmp/"hosts.yml", play, success=False)
        self.assertEqual((self.tmp/"calls").read_text().count("port list"), 2)
        self.assertNotIn("node deploy", (self.tmp/"calls").read_text())
        self.env["PILOT"] = self.data["nodes"][0]["node_id"]
        self.run_local("ansible-playbook", "-i", self.tmp/"hosts.yml", play)
        self.assertEqual((self.tmp/"calls").read_text().count("node deploy"), 1)

    def test_no_deployment_from_examples_or_controller(self):
        self.run_local("python3", "scripts/targets.py", "preflight", "inventory/prod/hosts.yml",
                       "invalid", success=False)
        self.run_local("python3", "scripts/targets.py", "iso", EXAMPLE, "pxe-controller", success=False)

    def test_explicit_failed_and_unknown_states(self):
        for state in ("error", "cleaning", "active"):
            self.env["STATE"] = state
            self.run_local("python3", GUARD, stdin=self.path.read_text(), success=False)
        self.assertNotIn("node deploy", (self.tmp/"calls").read_text())

    def test_netboot_cannot_target_another_controller(self):
        hosts = yaml.safe_load((ROOT/"inventory/prod/hosts.yml").read_text())
        groups = hosts["all"]["children"]["baremetal"]["children"]
        controller = next(iter(groups["pxe_controller"]["hosts"]))
        other = next(iter(groups["pxe_targets"]["hosts"]))
        groups["pxe_controller"]["hosts"][other] = groups["pxe_targets"]["hosts"][other]
        inv = self.tmp/"hosts.yml"
        inv.write_text(yaml.safe_dump(hosts))
        variables = dict(ansible_connection="local", ansible_become=False,
                         debian_netboot_controller=controller,
                         debian_netboot_targets={other: {"disk":"/dev/sda", "disk_id": "test-disk"}})
        out = self.run_local("ansible-playbook", "-i", inv, "--check", "-e", json.dumps(variables),
                             "ansible/playbooks/20-provisioning/02_debian_netboot.yml", success=False)
        self.assertIn("intersect(groups.get('pxe_controller'", out)

    def test_cache_integrity_aborts_before_glance(self):
        cache = self.tmp/"cache"
        cache.mkdir()
        (cache/"ipa.kernel").write_bytes(b"stale")
        output = self.run_local("scripts/kolla/upload_glance_images.sh", "--nodes-json", self.path,
                       "--cache-dir", cache, success=False)
        self.assertIn("ipa.kernel", output)
        self.assertFalse((self.tmp/"calls").exists())
