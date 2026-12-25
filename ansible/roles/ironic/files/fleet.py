"""Read-only preflight shared by Standalone and Kolla."""
import argparse
import json
import os
import re
import subprocess
import sys
import time
from uuid import UUID


def device(value):
    if isinstance(value, dict):
        result = value
    elif "=" in value:
        key, ident = value.split("=", 1)
        result = {key: ident}
    else:
        result = {"name": value}
    if len(result) != 1:
        raise ValueError("Se requiere un identificador único de disco")
    key, ident = next(iter(result.items()))
    if key == "name" and re.fullmatch(r"/dev/([sv]d[a-z]+|nvme\d+n\d+)", ident):
        return result
    if key in ("serial", "wwn") and re.fullmatch(r"[A-Za-z0-9_.:-]+", ident):
        return result
    raise ValueError("Disco ausente o inválido")


def select(data, target, pilot):
    if target != "prod" or target != data["target"]:
        raise ValueError("Entorno incorrecto")
    nodes = data["nodes"]
    ids = {n["node_id"] for n in nodes}
    selected = set(pilot.split(",")) if pilot else ids
    if not selected or not selected <= ids or len(ids) != len(nodes):
        raise ValueError("Selección de destinos inválida")
    result = [n for n in nodes if n["node_id"] in selected]
    for key in ("hostname", "mac"):
        if len({n[key].lower() for n in result}) != len(result):
            raise ValueError(f"{key} duplicado")
    for n in result:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,62}", n["hostname"]):
            raise ValueError("Nombre inválido")
        if not re.fullmatch(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}", n["mac"]):
            raise ValueError("MAC inválida")
        hint = device(n["root_device"])
        if target == "prod" and "name" in hint:
            raise ValueError("Producción requiere serial= o wwn= del disco aprobado")
    return result


def inspect_node(node, target, read, states):
    name = node["hostname"]
    info = read("node", "show", name, "-f", "json")
    uid = str(UUID(info["uuid"]))
    if info["name"] != name or info["provision_state"] not in states or info["maintenance"]:
        raise ValueError(f"{name}: identidad, mantenimiento o estado incorrecto ({info['provision_state']})")
    ports = read("port", "list", "--node", uid, "-f", "json")
    if len(ports) != 1 or ports[0].get("address", ports[0].get("Address", "")).lower() != node["mac"]:
        raise ValueError(f"{name}: MAC ajena, ausente o puertos ambiguos")
    hint = device(node["root_device"])
    if info["properties"].get("root_device") != hint:
        raise ValueError(f"{name}: disco de Ironic distinto del aprobado")
    if target == "prod" or "name" not in hint:
        snapshot = read("node", "inventory", "save", uid)
        disks = snapshot.get("inventory", snapshot)["disks"]
        if sum(all(d.get(k) == v for k, v in hint.items()) for d in disks) != 1:
            raise ValueError(f"{name}: disco ausente o ambiguo en la inspección")
    print(f"{target} {name} {uid} {node['mac']} {hint} {node.get('image', '')}", file=sys.stderr)
    return uid


def wait_active(uuids, read, timeout):
    deadline = time.monotonic() + timeout
    pending = dict(uuids)
    while pending:
        for name, uid in list(pending.items()):
            info = read("node", "show", uid, "-f", "json")
            state = info["provision_state"]
            print(name, uid, state, file=sys.stderr)
            if info["name"] != name or info["maintenance"] or state not in (
                    "deploying", "wait call-back", "deploy wait", "active"):
                raise ValueError(f"{name}: {state} {info.get('last_error')}")
            if state == "active":
                del pending[name]
        if pending:
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Pendientes: {pending}")
            time.sleep(5)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--kolla", action="store_true")
    parser.add_argument("--before-manage", action="store_true")
    parser.add_argument("--select", action="store_true")
    parser.add_argument("--wait", type=int)
    args = parser.parse_args()
    data = json.load(sys.stdin)
    target = os.environ["TARGET"]
    nodes = select(data, target, os.getenv("PILOT", ""))
    if args.select:
        data["nodes"] = nodes
        json.dump(data, sys.stdout)
        return

    def read(*parts):
        cmd = (["openstack"] if args.kolla else []) + ["baremetal", *parts]
        return json.loads(subprocess.check_output(cmd, timeout=45))

    states = {"available", "deploy failed"}
    if args.before_manage:
        states.update({"enroll", "manageable"})
    if args.wait:
        states = {"deploying", "wait call-back", "deploy wait", "active"}
    mapping = {n["hostname"]: inspect_node(n, target, read, states) for n in nodes}
    if len(set(mapping.values())) != len(nodes):
        raise ValueError("UUID repetido")
    if args.wait:
        wait_active(mapping, read, args.wait)
    json.dump(mapping, sys.stdout)


if __name__ == "__main__":
    main()
