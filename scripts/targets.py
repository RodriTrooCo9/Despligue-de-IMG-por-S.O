"""Validated, unambiguous CSV selection for the shell helpers."""
import json
import os
import sys
from pathlib import Path

import yaml

from sync_inventory_from_csv import (
    REPO_ROOT,
    load_and_validate_csv,
    load_target_group_vars,
    validate_network,
)


def main():
    action, path, *args = sys.argv[1:]
    env = os.getenv("TARGET", "prod")
    if env != "prod":
        raise SystemExit("Entorno no permitido")
    if action not in ("kolla", "controller", "preflight", "iso"):
        raise SystemExit("Acción no permitida")
    config = load_target_group_vars(env)
    if action == "kolla":
        data = json.loads(Path(path).read_text())
        if data["target"] != env or data["network"]["pxe_ip"] != config["pxe_ip"]:
            raise SystemExit("Regenera Kolla para este entorno")
        return
    if action in ("controller", "preflight"):
        source = Path(path)
        if not source.is_file():
            raise SystemExit("Falta inventario")
        groups = yaml.safe_load(source.read_text())["all"]["children"]["baremetal"]["children"]
        controllers = groups["pxe_controller"]["hosts"]
        if len(controllers) != 1:
            raise SystemExit("Se requiere un controlador por segmento")
        controller, host = next(iter(controllers.items()))
        if action == "controller":
            print(controller)
            return
        if source.resolve().name == "hosts.yml":
            raise SystemExit("Inventario de ejemplo. Ejecuta make sync-inventory para este TARGET")
        if args != [controller] or host["ansible_host"] not in (config["pxe_ip"], config["pxe_mgmt_ip"]):
            raise SystemExit("Controlador no válido para este entorno")
        targets = groups["pxe_targets"]["hosts"]
        ids = os.environ["PILOT"].split(",") if os.getenv("PILOT") else list(targets)
        if not ids or len(set(ids)) != len(ids) or set(ids) - targets.keys() or controller in ids:
            raise SystemExit("Selección de lote inválida")
        print(f"{env}: controlador {controller}, {len(ids)} destinos seleccionados")
        for name in ids:
            node = targets[name]
            if node["mac"].lower() == host["mac"].lower():
                raise SystemExit("MAC del controlador en los destinos")
            print(name, node["mac"], node.get("root_device"), node.get("ironic_image", config["ironic_image_name"]))
        return
    rows = load_and_validate_csv(Path(path), allow_low_spec=action == "iso")
    validate_network(rows, config)
    nodes = [r for r in rows if r.role == "pxe_target"]
    matches = [r for r in nodes if args[0] in (r.node_id, r.hostname)]
    if len(matches) != 1:
        raise SystemExit("Destino inexistente o ambiguo")
    n = matches[0]
    print(n.hostname, n.mac, n.ip, n.user, n.password_hash, config["pxe_netmask"],
          config["pxe_gateway"], config["pxe_dns"], sep="\n")


if __name__ == "__main__":
    main()
