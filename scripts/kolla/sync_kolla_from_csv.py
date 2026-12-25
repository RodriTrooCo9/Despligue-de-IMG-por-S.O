#!/usr/bin/env python3
"""Sincroniza inventory/nodes.csv hacia artefactos aislados de OpenStack Kolla.

Reutiliza las validaciones de scripts/sync_inventory_from_csv.py y genera
exclusivamente en openstack/generated/ (o --output-dir):
  - multinode   (inventario Kolla-Ansible solo con pxe_controller)
  - globals.yml (configuración Kolla sin placeholders, perfil minimal por defecto)
  - nodes.json  (manifiesto de pxe_targets con permisos 0600, sin claves planas)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from sync_inventory_from_csv import (  # noqa: E402
    CSVValidationError,
    DEFAULT_CSV,
    DEFAULT_ENV,
    IMAGE_NAME_RE,
    NodeRecord,
    load_and_validate_csv,
    load_env_file,
    validate_ipv4,
    validate_network,
)

DEFAULT_OUTPUT_DIR = REPO_ROOT / "openstack" / "generated"
DEFAULT_GLOBALS_TEMPLATE = REPO_ROOT / "openstack" / "globals.yml"
DEFAULT_IMAGES_CATALOG = REPO_ROOT / "openstack" / "images.yml"
DEFAULT_GLANCE_IMAGE = "debian-13-amd64"
PLACEHOLDER_RE = re.compile(r"<[A-Z0-9_]+>")

MINIMAL_DISABLED_SERVICES = (
    "enable_nova",
    "enable_neutron",
    "enable_ironic_neutron_agent",
    "enable_horizon",
    "enable_openvswitch",
    "enable_ovn",
)


def _resolve_simple_jinja(value: Any, context: dict[str, Any], fallback: str = "") -> str:
    if value is None:
        return fallback
    text = str(value).strip()
    if not text:
        return fallback
    match = re.fullmatch(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}", text)
    if match:
        ref_key = match.group(1)
        ref_val = context.get(ref_key)
        return str(ref_val).strip() if ref_val else fallback
    return text


def load_target_group_vars(target: str) -> dict[str, Any]:
    group_vars_dir = REPO_ROOT / "inventory" / target / "group_vars" / "all"
    vars_path = group_vars_dir / "vars.yml"
    if not vars_path.is_file():
        raise FileNotFoundError(f"No se encontró el archivo de variables del entorno: {vars_path}")
    data = yaml.safe_load(vars_path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError(f"Contenido YAML inválido en {vars_path}")
    local_path = group_vars_dir / "local.yml"
    if local_path.is_file() and os.environ.get("IGNORE_LOCAL_GROUP_VARS") != "1":
        local_data = yaml.safe_load(local_path.read_text(encoding="utf-8")) or {}
        if not isinstance(local_data, dict):
            raise ValueError(f"Contenido YAML inválido en {local_path}")
        data.update(local_data)
    return data


def load_default_image_from_catalog(catalog_path: Path = DEFAULT_IMAGES_CATALOG) -> str:
    if not catalog_path.is_file():
        return DEFAULT_GLANCE_IMAGE
    data = yaml.safe_load(catalog_path.read_text(encoding="utf-8")) or {}
    if isinstance(data, dict):
        default_img = str(data.get("default_os_image", "")).strip()
        if default_img:
            return default_img
    return DEFAULT_GLANCE_IMAGE


def _set_yaml_key(content: str, key: str, quoted_value: str) -> str:
    pattern = re.compile(rf"^({re.escape(key)}:\s*).*$", flags=re.MULTILINE)
    replacement = rf'\1"{quoted_value}"'
    if pattern.search(content):
        return pattern.sub(replacement, content, count=1)
    return content.rstrip() + f'\n{key}: "{quoted_value}"\n'


def render_multinode(
    controllers: list[NodeRecord],
    group_vars: dict[str, Any],
    csv_label: str,
) -> str:
    admin_user = _resolve_simple_jinja(group_vars.get("admin_user"), group_vars, "debian")
    default_pxe_user = _resolve_simple_jinja(group_vars.get("pxe_ssh_user"), group_vars, admin_user)
    ssh_key = _resolve_simple_jinja(
        group_vars.get("ansible_ssh_private_key_file"),
        group_vars,
        "~/.ssh/id_ed25519",
    )

    lines = [
        f"# Generado automáticamente desde {csv_label} por scripts/kolla/sync_kolla_from_csv.py",
        "# Contiene únicamente el/los controlador(es) PXE (excluye pxe_targets).",
        "[control]",
    ]
    for ctrl in controllers:
        host_ip = ctrl.mgmt_ip or ctrl.ip
        ssh_user = ctrl.user or default_pxe_user
        lines.append(
            f"{ctrl.hostname} ansible_host={host_ip} ansible_user={ssh_user} "
            f"ansible_ssh_private_key_file={ssh_key}"
        )

    lines.extend(
        [
            "",
            "[network:children]",
            "control",
            "",
            "[compute:children]",
            "control",
            "",
            "[monitoring:children]",
            "control",
            "",
            "[storage:children]",
            "control",
            "",
            "[deployment]",
            "localhost ansible_connection=local",
        ]
    )

    stock = Path(sys.prefix) / "share/kolla-ansible/ansible/inventory/multinode"
    if stock.is_file():
        content = stock.read_text(encoding="utf-8")
        lines.append(content[content.index("[baremetal:children]"):])
    else:
        lines.append("# OFFLINE_PREVIEW")
        for group in ("baremetal common mariadb rabbitmq memcached keystone glance glance-api "
                      "ironic ironic-api ironic-conductor ironic-tftp ironic-http ironic-inspector").split():
            lines.extend([f"[{group}:children]", "control"])
    rendered = "\n".join(lines) + "\n"
    leftover = PLACEHOLDER_RE.findall(rendered)
    if leftover:
        raise ValueError(f"Quedaron placeholders sin resolver en multinode: {', '.join(sorted(set(leftover)))}")
    return rendered


def render_globals_yml(
    template_path: Path,
    controllers: list[NodeRecord],
    targets: list[NodeRecord],
    group_vars: dict[str, Any],
    profile: str,
    vip_override: str | None,
    iface_override: str | None,
    csv_label: str,
) -> str:
    if not template_path.is_file():
        raise FileNotFoundError(f"No se encontró la plantilla Kolla globals.yml: {template_path}")

    raw_template = template_path.read_text(encoding="utf-8")

    iface = (iface_override or str(group_vars.get("pxe_iface", "")).strip()).strip()
    if not iface:
        raise ValueError("No se pudo determinar la interfaz de red (define pxe_iface en vars.yml o usa --iface).")

    dhcp_start = str(group_vars.get("dhcp_range_start", "")).strip()
    dhcp_end = str(group_vars.get("dhcp_range_end", "")).strip()
    if not dhcp_start or not dhcp_end:
        raise ValueError("Faltan dhcp_range_start o dhcp_range_end en group_vars/all/vars.yml.")
    validate_ipv4(dhcp_start, "dhcp_range_start")
    validate_ipv4(dhcp_end, "dhcp_range_end")

    controller_bind_ip = str(group_vars.get("pxe_ip", "")).strip() or controllers[0].ip
    validate_ipv4(controller_bind_ip, "pxe_ip")

    if vip_override:
        vip_address = validate_ipv4(vip_override, "vip")
        target_ips = {t.ip for t in targets if t.ip}
        if vip_address in target_ips:
            raise ValueError(
                f"La VIP '{vip_address}' colisiona con la IP estática de un nodo pxe_target en el CSV."
            )
        enable_ha = "yes"
    else:
        vip_address = controller_bind_ip
        enable_ha = "no"

    rendered = (
        raw_template.replace("<REPO_PATH>", str(REPO_ROOT))
        .replace("<LAN_INTERFACE>", iface)
        .replace("<KOLLA_INTERNAL_VIP>", vip_address)
        .replace("<IRONIC_DHCP_RANGE_START>", dhcp_start)
        .replace("<IRONIC_DHCP_RANGE_END>", dhcp_end)
    )

    rendered = _set_yaml_key(rendered, "enable_haproxy", enable_ha)
    rendered = _set_yaml_key(rendered, "enable_keepalived", enable_ha)
    rendered = _set_yaml_key(rendered, "enable_proxysql", enable_ha)

    if profile == "minimal":
        for svc_key in MINIMAL_DISABLED_SERVICES:
            rendered = _set_yaml_key(rendered, svc_key, "no")

    header = (
        f"# Generado automáticamente desde {csv_label} por scripts/kolla/sync_kolla_from_csv.py\n"
        f"# Perfil: {profile} | HAProxy/Keepalived: {enable_ha} | VIP/Bind: {vip_address}\n"
    )
    if rendered.startswith("---\n"):
        rendered = "---\n" + header + rendered[4:]
    else:
        rendered = "---\n" + header + rendered

    leftover = PLACEHOLDER_RE.findall(rendered)
    if leftover:
        raise ValueError(f"Quedaron placeholders sin resolver en globals.yml: {', '.join(sorted(set(leftover)))}")

    # Validar sintaxis YAML resultante
    parsed = yaml.safe_load(rendered)
    if not isinstance(parsed, dict):
        raise ValueError("El archivo globals.yml generado no es un diccionario YAML válido.")

    return rendered


def build_nodes_payload(
    targets: list[NodeRecord],
    group_vars: dict[str, Any],
    target: str,
    profile: str,
    default_image: str,
    csv_label: str,
    env_defaults: dict[str, str],
) -> dict[str, Any]:
    admin_user = _resolve_simple_jinja(group_vars.get("admin_user"), group_vars, "debian")
    default_target_user = _resolve_simple_jinja(group_vars.get("target_ssh_user"), group_vars, admin_user)
    default_root_gb = int(group_vars.get("ironic_image_root_gb", 20))

    raw_pwauth = env_defaults.get("SSH_PWAUTH", "")
    if raw_pwauth:
        target_ssh_pwauth = raw_pwauth.strip().lower() in {"1", "true", "yes"}
    else:
        target_ssh_pwauth = bool(group_vars.get("target_ssh_pwauth", False))

    raw_verify_ca = env_defaults.get("REDFISH_VERIFY_CA", "")
    redfish_verify_ca = raw_verify_ca.strip().lower() in {"1", "true", "yes"}

    network_meta = {
        "provisioning_domain": str(
            group_vars.get("provisioning_domain", "baremetal.local")
        ).strip(),
        "pxe_ip": str(group_vars.get("pxe_ip", "")).strip(),
        "pxe_subnet": str(group_vars.get("pxe_subnet", "")).strip(),
        "pxe_netmask": str(group_vars.get("pxe_netmask", "255.255.255.0")).strip(),
        "pxe_gateway": str(group_vars.get("pxe_gateway", "")).strip(),
        "pxe_dns": str(group_vars.get("pxe_dns", "1.1.1.1")).strip(),
        "pxe_iface": str(group_vars.get("pxe_iface", "")).strip(),
        "dhcp_range_start": str(group_vars.get("dhcp_range_start", "")).strip(),
        "dhcp_range_end": str(group_vars.get("dhcp_range_end", "")).strip(),
        "ironic_ssh_pubkey_file": str(group_vars.get("ironic_ssh_pubkey_file", "~/.ssh/id_ed25519.pub")).strip(),
        "ironic_extra_packages": group_vars.get("ironic_extra_packages", ["qemu-guest-agent", "python3"]),
        "target_ssh_pwauth": target_ssh_pwauth,
        "redfish_verify_ca": redfish_verify_ca,
        "default_image": default_image,
        "admin_user": admin_user,
        "target_ssh_user": default_target_user,
    }

    node_entries: list[dict[str, Any]] = []
    for node in targets:
        local_gb = max(node.disk_gb - 8, 1)
        node_entries.append(
            {
                "node_id": node.node_id,
                "hostname": node.hostname,
                "mac": node.mac.lower(),
                "ip": node.ip,
                "ip_mode": node.ip_mode,
                "cpus": node.cpus,
                "ram_gb": node.ram_gb,
                "memory_mb": node.ram_gb * 1024,
                "disk_gb": node.disk_gb,
                "local_gb": local_gb,
                "root_gb": min(default_root_gb, local_gb),
                "boot_mode": node.boot_mode,
                "root_device": node.root_device,
                "user": node.user or default_target_user,
                "driver": node.driver or "manual-management",
                "bmc_ip": node.bmc_ip,
                "bmc_system_id": node.bmc_system_id,
                "image": node.image or default_image,
                "password_hash": node.password_hash,
            }
        )

    return {
        "generated_from": csv_label,
        "target": target,
        "profile": profile,
        "network": network_meta,
        "nodes": node_entries,
    }


def _write_secure_file(path: Path, content: str, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        raise


def fingerprints(args, outputs=False):
    # Los hashes de contraseña tienen sal aleatoria. Validar los archivos
    # publicados y sus fuentes sin regenerar ni imprimir secretos.
    if outputs:
        paths = [args.output_dir / name for name in ("multinode", "globals.yml", "nodes.json")]
    else:
        paths = [
            args.csv, args.env_file, DEFAULT_GLOBALS_TEMPLATE, DEFAULT_IMAGES_CATALOG,
            REPO_ROOT / "inventory" / args.target / "group_vars/all/vars.yml",
            REPO_ROOT / "inventory" / args.target / "group_vars/all/local.yml",
            REPO_ROOT / "openstack/config/ironic.conf",
            Path(__file__), SCRIPTS_DIR / "sync_inventory_from_csv.py",
            Path(sys.prefix) / "share/kolla-ansible/ansible/inventory/multinode",
        ]
    return {
        str(path.resolve()): hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
        for path in paths if path is not None
    }


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Genera artefactos aislados de OpenStack Kolla (multinode, globals.yml, nodes.json) "
            "a partir del mismo inventory/nodes.csv."
        )
    )
    parser.add_argument(
        "--csv",
        type=Path,
        default=DEFAULT_CSV,
        help=f"Ruta al archivo CSV de nodos (default: {DEFAULT_CSV.relative_to(REPO_ROOT)})",
    )
    parser.add_argument(
        "--target",
        choices=("prod",),
        default="prod",
        help="Entorno base para leer group_vars/all/vars.yml (default: prod)",
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        default=DEFAULT_ENV,
        help="Archivo .env opcional para fallback de contraseña/SSH (default: .env si existe)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help=f"Directorio de salida aislado (default: {DEFAULT_OUTPUT_DIR.relative_to(REPO_ROOT)})",
    )
    parser.add_argument(
        "--profile",
        choices=("minimal", "full"),
        default="minimal",
        help="Perfil de servicios Kolla: minimal (Keystone+Glance+Ironic) o full (default: minimal)",
    )
    parser.add_argument(
        "--vip",
        default=None,
        help="VIP interna opcional; si se especifica habilita HAProxy y Keepalived (default: sin HAProxy)",
    )
    parser.add_argument(
        "--iface",
        default=None,
        help="Sobrescribe network_interface / ironic_dnsmasq_interface (default: pxe_iface de group_vars)",
    )
    parser.add_argument(
        "--default-image",
        default=None,
        help="Imagen Glance por defecto cuando la columna image del CSV está vacía (default: debian-13-amd64)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Valida y renderiza en memoria sin escribir archivos en disco",
    )
    parser.add_argument(
        "--allow-low-spec",
        action="store_true",
        help="Permite nodos pxe_target con ram_gb < 4 o disk_gb < 28",
    )
    parser.add_argument("--verify", action="store_true", help="Rechazar artefactos desactualizados sin escribir")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    csv_path = args.csv.resolve()
    env_path = args.env_file.resolve() if args.env_file else None
    output_dir = args.output_dir.resolve()

    stamp = output_dir / ".sync.json"
    inputs = fingerprints(args)
    if args.verify:
        try:
            expected = json.loads(stamp.read_text())
            actual = {"inputs": inputs, "outputs": fingerprints(args, True),
                      "target": args.target, "profile": args.profile}
            if expected != actual or None in actual["outputs"].values():
                raise ValueError
        except (OSError, ValueError):
            print("ERROR: Configuración Kolla ausente o desactualizada. Ejecuta make kolla-sync en el mismo entorno.", file=sys.stderr)
            return 1
        return 0

    default_image = (args.default_image or load_default_image_from_catalog()).strip()
    if not IMAGE_NAME_RE.match(default_image):
        print(f"ERROR: --default-image inválido '{default_image}'.", file=sys.stderr)
        return 1

    try:
        records = load_and_validate_csv(
            csv_path,
            allow_low_spec=args.allow_low_spec,
            env_path=env_path,
        )
    except CSVValidationError as exc:
        print("ERROR: Validación del CSV fallida:", file=sys.stderr)
        for err in exc.errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    try:
        group_vars = load_target_group_vars(args.target)
    except (FileNotFoundError, ValueError, yaml.YAMLError) as exc:
        print(f"ERROR: No se pudo cargar group_vars para target '{args.target}': {exc}", file=sys.stderr)
        return 1

    controllers = [r for r in records if r.role == "pxe_controller"]
    targets = [r for r in records if r.role == "pxe_target"]

    try:
        csv_label = str(csv_path.relative_to(REPO_ROOT))
    except ValueError:
        csv_label = str(csv_path)

    env_defaults = load_env_file(env_path)

    try:
        validate_network(records, group_vars)
        multinode_content = render_multinode(controllers, group_vars, csv_label)
        globals_content = render_globals_yml(
            template_path=DEFAULT_GLOBALS_TEMPLATE,
            controllers=controllers,
            targets=targets,
            group_vars=group_vars,
            profile=args.profile,
            vip_override=args.vip,
            iface_override=args.iface,
            csv_label=csv_label,
        )
        nodes_payload = build_nodes_payload(
            targets=targets,
            group_vars=group_vars,
            target=args.target,
            profile=args.profile,
            default_image=default_image,
            csv_label=csv_label,
            env_defaults=env_defaults,
        )
    except (FileNotFoundError, ValueError, yaml.YAMLError) as exc:
        print(f"ERROR: Fallo al generar artefactos Kolla: {exc}", file=sys.stderr)
        return 1

    if args.check:
        print(
            f"[OK] Kolla sync válido ({csv_label}): perfil={args.profile}, "
            f"{len(controllers)} controlador(es), {len(targets)} destino(s), "
            f"imagen por defecto='{default_image}'. Destino: {output_dir}"
        )
        return 0

    if inputs != fingerprints(args):
        sys.exit("Cambiaron las entradas de Kolla durante la generación")
    stamp.unlink(missing_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "multinode").write_text(multinode_content, encoding="utf-8")
    (output_dir / "globals.yml").write_text(globals_content, encoding="utf-8")
    _write_secure_file(
        output_dir / "nodes.json",
        json.dumps(nodes_payload, indent=2, ensure_ascii=False) + "\n",
        mode=0o600,
    )

    _write_secure_file(stamp, json.dumps({
        "inputs": inputs, "outputs": fingerprints(args, True),
        "target": args.target, "profile": args.profile,
    }))

    print(
        f"[OK] Artefactos Kolla generados en {output_dir} desde {csv_label} "
        f"(perfil={args.profile}, {len(controllers)} controlador(es), {len(targets)} destino(s), "
        f"imagen por defecto='{default_image}')."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
