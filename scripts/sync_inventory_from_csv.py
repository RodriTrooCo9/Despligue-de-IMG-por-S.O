#!/usr/bin/env python3
"""Sincroniza y valida un inventario CSV hacia generated.yml de Ansible.

Lee inventory/nodes.csv (o cualquier CSV indicado con --csv), valida reglas de
red, hardware y portabilidad (AGENTS.md), y genera inventory/<target>/generated.yml.
"""

from __future__ import annotations

import os
import tempfile
import yaml
import argparse
import csv
import ipaddress
import json
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable
from urllib.parse import urlparse

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CSV = REPO_ROOT / "inventory" / "nodes.csv"
DEFAULT_ENV = REPO_ROOT / ".env"

HOSTNAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9-]{0,62}$")
MAC_OCTET_RE = re.compile(r"^[0-9a-fA-F]{2}$")
CRYPT_HASH_RE = re.compile(r"^\$(6|y|5)\$[^:\s]+$")
IMAGE_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")
VALID_ROLES = {"pxe_controller", "pxe_target"}
VALID_BOOT_MODES = {"uefi", "bios"}
VALID_DRIVERS = {"manual-management", "redfish", "idrac", "ipmi"}
BMC_REQUIRED_DRIVERS = {"redfish", "idrac", "ipmi"}
REQUIRED_COLUMNS = {"id", "mac", "hostname", "ip", "role"}
MIN_TARGET_RAM_GB = 4
MIN_TARGET_DISK_GB = 28  # baremetal.yaml.j2 calcula local_gb = disk_gb - 8 (>= 20 GB)

SCHEMA_HELP = """\
Ubicación recomendada del CSV: inventory/nodes.csv
Formato: UTF-8 (compatible con BOM y CRLF de Excel/LibreOffice), separado por comas (,).

Columnas (en cualquier orden por cabecera; se recomienda este orden):
  1. id          (OBLIGATORIA) Clave única del nodo en Ansible (ej. node-01, node-03)
  2. mac         (OBLIGATORIA) Dirección MAC de 6 octetos (ej. 52:54:00:11:22:01)
  3. hostname    (OBLIGATORIA) Nombre del equipo en SO/DNS/Ironic (ej. node-01)
  4. ip          (Opcional en targets, OBLIGATORIA en pxe_controller)
                               IPv4 fija (ej. 10.200.29.11) o vacío/'dhcp' para IP automática
  5. role        (OBLIGATORIA) 'pxe_controller' o 'pxe_target'
  6. ram_gb      (Opcional)    RAM en GB (default: 4; mínimo 4 en pxe_target para Ironic)
  7. disk_gb     (Opcional)    Disco en GB (default: 30; mínimo 28 en pxe_target para Ironic)
  8. bmc_ip      (Opcional)    IPv4 o URL http(s)://host[:puerto] de BMC/iDRAC/IPMI (obligatoria si driver es redfish/idrac/ipmi)
  9. cpus        (Opcional)    Cantidad de CPUs/vCPUs (default: 2)
 10. boot_mode   (Opcional)    'uefi' (default, recomendado) o 'bios'
 11. root_device (Ironic)      Identificador único de disco en producción: serial=... o wwn=...
 12. user        (Opcional)    Usuario SSH del nodo (si vacío, usa group_vars: pxe_ssh_user/target_ssh_user)
 13. mgmt_ip     (Opcional)    IPv4 de gestión del pxe_controller (si vacía, usa la columna ip)
 14. password    (Opcional)    Contraseña única para ese nodo (texto plano o hash $6$/$y$).
                               Se convierte automáticamente a hash SHA-512 en generated.yml.
                               Si se deja vacía, toma el fallback de .env o group_vars/all/vars.yml.
 15. image       (Opcional)    Nombre lógico de imagen en Glance (ej. debian-13-amd64) para Opción 3 Kolla.
                               Si se deja vacía, usa la imagen por defecto (debian-13-amd64).
 16. driver      (Opcional)    Driver Ironic: 'manual-management' (default), 'redfish', 'idrac' o 'ipmi'.
 17. bmc_system_id (Opcional)  Ruta Redfish del sistema (ej. /redfish/v1/Systems/System.Embedded.1 o UUID en sushy-emulator).

Nota de seguridad:
  inventory/nodes.csv está ignorado en .gitignore; usa inventory/nodes.example.csv como plantilla.
  Nunca subas contraseñas en texto plano a Git.
"""


@dataclass(frozen=True)
class NodeRecord:
    line_num: int
    node_id: str
    mac: str
    hostname: str
    ip: str  # "" si DHCP
    ip_mode: str  # "static" | "dhcp"
    role: str  # "pxe_controller" | "pxe_target"
    cpus: int
    ram_gb: int
    disk_gb: int
    boot_mode: str
    root_device: str
    user: str
    mgmt_ip: str
    bmc_ip: str
    password_hash: str = ""
    image: str = ""
    driver: str = ""
    bmc_system_id: str = ""


class CSVValidationError(Exception):
    """Error acumulado con todos los fallos encontrados al validar el CSV."""

    def __init__(self, errors: list[str]) -> None:
        self.errors = errors
        super().__init__("\n".join(errors))


def normalize_mac(raw_mac: str) -> str:
    cleaned = raw_mac.strip().replace("-", ":")
    parts = cleaned.split(":")
    if len(parts) != 6 or not all(MAC_OCTET_RE.match(p) for p in parts):
        raise ValueError(f"MAC inválida '{raw_mac}' (se esperan 6 octetos hexadecimales, ej. 52:54:00:11:22:01)")
    return ":".join(p.lower() for p in parts)


def validate_ipv4(raw_ip: str, field_name: str) -> str:
    val = raw_ip.strip()
    try:
        ip_obj = ipaddress.IPv4Address(val)
    except ValueError as exc:
        raise ValueError(f"{field_name} inválida '{raw_ip}' (se espera una dirección IPv4 válida)") from exc
    return str(ip_obj)


def validate_bmc_address(raw_bmc: str) -> str:
    val = raw_bmc.strip()
    if val.startswith(("http://", "https://")):
        if any(ch.isspace() for ch in val):
            raise ValueError(f"bmc_ip inválida '{raw_bmc}' (la URL no debe contener espacios)")
        parsed = urlparse(val)
        try:
            port = parsed.port
        except ValueError as exc:
            raise ValueError(f"bmc_ip inválida '{raw_bmc}' (puerto inválido en URL)") from exc
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
            or (port is not None and not (1 <= port <= 65535))
        ):
            raise ValueError(
                f"bmc_ip inválida '{raw_bmc}' (se espera IPv4 o URL http(s)://host[:puerto])"
            )
        return val.rstrip("/")
    return validate_ipv4(val, "bmc_ip")


def hash_password_sha512(raw_password: str) -> str:
    val = raw_password.strip()
    if not val:
        return ""
    if CRYPT_HASH_RE.match(val):
        return val
    if shutil.which("openssl"):
        res = subprocess.run(
            ["openssl", "passwd", "-6", "-stdin"],
            input=val,
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode == 0 and res.stdout.strip().startswith("$6$"):
            return res.stdout.strip()
    if shutil.which("mkpasswd"):
        res = subprocess.run(
            ["mkpasswd", "-m", "sha-512", "-s"],
            input=val + "\n",
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode == 0 and res.stdout.strip().startswith("$6$"):
            return res.stdout.strip()
    raise RuntimeError(
        "No se encontró 'openssl' ni 'mkpasswd' para generar el hash SHA-512 de la columna password."
    )


def load_env_file(env_path: Path | None) -> dict[str, str]:
    if env_path is None or not env_path.is_file():
        return {}
    env_vars: dict[str, str] = {}
    for raw_line in env_path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        env_vars[key] = value
    return env_vars


def parse_positive_int(raw_val: str, field_name: str, default: int) -> int:
    val = raw_val.strip()
    if not val:
        return default
    try:
        parsed = int(val)
    except ValueError as exc:
        raise ValueError(f"{field_name} debe ser un número entero, recibido '{raw_val}'") from exc
    if parsed <= 0:
        raise ValueError(f"{field_name} debe ser mayor que 0, recibido {parsed}")
    return parsed


def _iter_non_comment_lines(csv_path: Path) -> Iterable[tuple[int, str]]:
    with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
        for line_num, raw_line in enumerate(fh, start=1):
            stripped = raw_line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            yield line_num, raw_line


def load_and_validate_csv(
    csv_path: Path,
    allow_low_spec: bool = False,
    env_path: Path | None = None,
) -> list[NodeRecord]:
    if not csv_path.is_file():
        raise CSVValidationError([f"No se encontró el archivo CSV: {csv_path}"])

    env_defaults = load_env_file(env_path)
    default_pw_hash = env_defaults.get("TARGET_USER_PASSWORD_HASH", "").strip()
    if not default_pw_hash and env_defaults.get("TARGET_USER_PASSWORD", "").strip():
        try:
            default_pw_hash = hash_password_sha512(env_defaults["TARGET_USER_PASSWORD"])
        except RuntimeError as exc:
            raise CSVValidationError([str(exc)]) from exc

    indexed_lines = list(_iter_non_comment_lines(csv_path))
    if not indexed_lines:
        raise CSVValidationError([f"El archivo CSV está vacío: {csv_path}"])

    header_line_num, header_raw = indexed_lines[0]
    header_fields = [col.strip().lower() for col in next(csv.reader([header_raw]))]

    missing_cols = sorted(REQUIRED_COLUMNS - set(header_fields))
    if missing_cols:
        raise CSVValidationError(
            [
                f"Línea {header_line_num}: faltan columnas obligatorias en la cabecera CSV: {', '.join(missing_cols)}"
            ]
        )

    errors: list[str] = []
    records: list[NodeRecord] = []

    seen_ids: dict[str, int] = {}
    seen_hostnames: dict[str, int] = {}
    seen_macs: dict[str, int] = {}
    seen_ips: dict[str, int] = {}

    for line_num, raw_line in indexed_lines[1:]:
        values = next(csv.reader([raw_line]))
        if not any(v.strip() for v in values):
            continue

        row: dict[str, str] = {}
        for idx, col_name in enumerate(header_fields):
            if not col_name:
                continue
            row[col_name] = values[idx].strip() if idx < len(values) else ""

        prefix = f"Línea {line_num}"

        node_id = row.get("id", "")
        if not node_id or not HOSTNAME_RE.match(node_id):
            errors.append(f"{prefix}: id inválido '{node_id}' (use letras, números y guiones, sin espacios)")

        hostname = row.get("hostname", "")
        if not hostname or not HOSTNAME_RE.match(hostname):
            errors.append(f"{prefix}: hostname inválido '{hostname}' (RFC 1123: letras, números y guiones)")

        role = row.get("role", "").lower()
        if role not in VALID_ROLES:
            errors.append(f"{prefix}: role inválido '{role}' (use 'pxe_controller' o 'pxe_target')")

        mac = ""
        try:
            mac = normalize_mac(row.get("mac", ""))
        except ValueError as exc:
            errors.append(f"{prefix}: {exc}")

        raw_ip = row.get("ip", "")
        ip = ""
        ip_mode = "dhcp"
        if not raw_ip or raw_ip.lower() == "dhcp":
            if role == "pxe_controller":
                errors.append(f"{prefix}: el nodo '{node_id or hostname}' con role='pxe_controller' requiere una IPv4 fija")
            ip_mode = "dhcp"
        else:
            try:
                ip = validate_ipv4(raw_ip, "ip")
                ip_mode = "static"
            except ValueError as exc:
                errors.append(f"{prefix}: {exc}")

        cpus = 2
        try:
            cpus = parse_positive_int(row.get("cpus", ""), "cpus", default=2)
        except ValueError as exc:
            errors.append(f"{prefix}: {exc}")

        ram_gb = 4
        try:
            ram_gb = parse_positive_int(row.get("ram_gb", ""), "ram_gb", default=4)
        except ValueError as exc:
            errors.append(f"{prefix}: {exc}")

        disk_gb = 30
        try:
            disk_gb = parse_positive_int(row.get("disk_gb", ""), "disk_gb", default=30)
        except ValueError as exc:
            errors.append(f"{prefix}: {exc}")

        if role == "pxe_target" and not allow_low_spec:
            if ram_gb < MIN_TARGET_RAM_GB:
                errors.append(
                    f"{prefix}: '{node_id}' tiene ram_gb={ram_gb}; Ironic/IPA requiere mínimo {MIN_TARGET_RAM_GB} GB "
                    "(usa --allow-low-spec si solo usarás Debian Netboot)"
                )
            if disk_gb < MIN_TARGET_DISK_GB:
                errors.append(
                    f"{prefix}: '{node_id}' tiene disk_gb={disk_gb}; Ironic requiere mínimo {MIN_TARGET_DISK_GB} GB "
                    "(para garantizar local_gb >= 20 GB tras reservar 8 GB; usa --allow-low-spec para omitir)"
                )

        boot_mode = (row.get("boot_mode", "") or "uefi").lower()
        if boot_mode not in VALID_BOOT_MODES:
            errors.append(f"{prefix}: boot_mode inválido '{boot_mode}' (use 'uefi' o 'bios')")

        root_device = row.get("root_device", "")
        if root_device and not re.fullmatch(r"(/dev/(?:[sv]d[a-z]+|nvme\d+n\d+)|(?:serial|wwn)=[A-Za-z0-9_.:-]+)", root_device):
            errors.append(f"{prefix}: root_device inválido '{root_device}' (use un disco completo, serial=... o wwn=...)")

        user = row.get("user", "")
        if user and not re.match(r"^[a-z_][a-z0-9_-]{0,31}$", user):
            errors.append(f"{prefix}: user inválido '{user}' (use usuario Linux válido en minúsculas)")

        bmc_ip = ""
        raw_bmc_ip = row.get("bmc_ip", "")
        if raw_bmc_ip:
            try:
                bmc_ip = validate_bmc_address(raw_bmc_ip)
            except ValueError as exc:
                errors.append(f"{prefix}: {exc}")

        driver = row.get("driver", "").lower()
        if driver and driver not in VALID_DRIVERS:
            errors.append(
                f"{prefix}: driver inválido '{driver}' "
                f"(use uno de: {', '.join(sorted(VALID_DRIVERS))})"
            )
        if driver in BMC_REQUIRED_DRIVERS and not raw_bmc_ip:
            errors.append(
                f"{prefix}: el nodo '{node_id or hostname}' con driver='{driver}' requiere bmc_ip"
            )

        bmc_system_id = row.get("bmc_system_id", "")
        if bmc_system_id and any(ch.isspace() for ch in bmc_system_id):
            errors.append(
                f"{prefix}: bmc_system_id inválido '{bmc_system_id}' (no debe contener espacios)"
            )

        mgmt_ip = ""
        if row.get("mgmt_ip", ""):
            try:
                mgmt_ip = validate_ipv4(row["mgmt_ip"], "mgmt_ip")
            except ValueError as exc:
                errors.append(f"{prefix}: {exc}")
        elif role == "pxe_controller" and ip:
            mgmt_ip = ip

        password_hash = ""
        raw_pw = row.get("password", "")
        if raw_pw:
            try:
                password_hash = hash_password_sha512(raw_pw)
            except RuntimeError as exc:
                errors.append(f"{prefix}: {exc}")
        elif role == "pxe_target" and default_pw_hash:
            password_hash = default_pw_hash

        image = row.get("image", "")
        if image and not IMAGE_NAME_RE.match(image):
            errors.append(
                f"{prefix}: image inválida '{image}' "
                "(use letras, números, puntos, guiones o guiones bajos, máx. 64 caracteres)"
            )

        # Unicidad
        if node_id:
            if node_id in seen_ids:
                errors.append(f"{prefix}: id duplicado '{node_id}' (ya definido en línea {seen_ids[node_id]})")
            else:
                seen_ids[node_id] = line_num

        if hostname:
            if hostname in seen_hostnames:
                errors.append(
                    f"{prefix}: hostname duplicado '{hostname}' (ya definido en línea {seen_hostnames[hostname]})"
                )
            else:
                seen_hostnames[hostname] = line_num

        if mac:
            if mac in seen_macs:
                errors.append(f"{prefix}: mac duplicada '{mac}' (ya definida en línea {seen_macs[mac]})")
            else:
                seen_macs[mac] = line_num

        if ip:
            if ip in seen_ips:
                errors.append(f"{prefix}: ip duplicada '{ip}' (ya definida en línea {seen_ips[ip]})")
            else:
                seen_ips[ip] = line_num

        records.append(
            NodeRecord(
                line_num=line_num,
                node_id=node_id,
                mac=mac,
                hostname=hostname,
                ip=ip,
                ip_mode=ip_mode,
                role=role,
                cpus=cpus,
                ram_gb=ram_gb,
                disk_gb=disk_gb,
                boot_mode=boot_mode,
                root_device=root_device,
                user=user,
                mgmt_ip=mgmt_ip,
                bmc_ip=bmc_ip,
                password_hash=password_hash,
                image=image,
                driver=driver,
                bmc_system_id=bmc_system_id,
            )
        )

    controllers = [r for r in records if r.role == "pxe_controller"]
    targets = [r for r in records if r.role == "pxe_target"]

    if len(controllers) != 1:
        errors.append("Debe existir exactamente un nodo con role='pxe_controller' en el CSV.")
    if not targets:
        errors.append("Debe existir al menos un nodo con role='pxe_target' en el CSV.")

    if errors:
        raise CSVValidationError(errors)

    return records


def validate_network(records, config):
    net = ipaddress.IPv4Network(config["pxe_subnet"])
    controller = next(r for r in records if r.role == "pxe_controller")
    if controller.ip not in (config["pxe_ip"], config["pxe_mgmt_ip"]) or (
            controller.mgmt_ip and controller.mgmt_ip not in (config["pxe_ip"], config["pxe_mgmt_ip"])):
        raise ValueError("El controlador no corresponde al entorno")
    server, gateway, start, end = [ipaddress.IPv4Address(config[k]) for k in
                                   ("pxe_ip", "pxe_gateway", "dhcp_range_start", "dhcp_range_end")]
    reserved = {net.network_address, net.broadcast_address}
    if (any(ip not in net or ip in reserved for ip in (server, gateway, start, end))
            or server == gateway or start > end or any(start <= ip <= end for ip in (server, gateway))
            or str(net.netmask) != config["pxe_netmask"]):
        raise ValueError("Red, controlador, gateway o rango DHCP incoherentes")
    for node in records:
        if node.role == "pxe_target" and node.ip_mode == "static":
            ip = ipaddress.IPv4Address(node.ip)
            if ip not in net or ip in reserved | {server, gateway} or start <= ip <= end:
                raise ValueError(f"{node.hostname}: IP fuera de la subred o reservada")


def _yaml_str(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def render_hosts_yaml(records: list[NodeRecord], target: str, csv_label: str) -> str:
    controllers = [r for r in records if r.role == "pxe_controller"]
    targets = [r for r in records if r.role == "pxe_target"]

    env_title = "INVENTARIO DE PRODUCCIÓN / HARDWARE FÍSICO BARE-METAL"
    role_desc = "Controlador PXE y OpenStack Ironic Bare-Metal"

    lines: list[str] = [
        "---",
        "# ==============================================================================",
        f"# {env_title}",
        f"# Generado automáticamente desde {csv_label} por scripts/sync_inventory_from_csv.py",
        "# No editar manualmente si usas el flujo CSV; actualiza el CSV y ejecuta:",
        f"#   python3 scripts/sync_inventory_from_csv.py --target {target}",
        "# ==============================================================================",
        "all:",
        "  children:",
        "    baremetal:",
        "      children:",
        "        pxe_controller:",
        "          hosts:",
    ]

    for node in controllers:
        user_expr = node.user if node.user else "{{ pxe_ssh_user | default('debian') }}"
        lines.extend(
            [
                f"            {node.node_id}:",
                f"              ansible_host: {node.ip}",
                f"              ansible_user: {_yaml_str(user_expr)}",
                f"              node_id: {node.node_id}",
                f"              cluster_hostname: {node.hostname}",
                f"              mac: {_yaml_str(node.mac)}",
                f"              cpus: {node.cpus}",
                f"              ram_gb: {node.ram_gb}",
                f"              disk_gb: {node.disk_gb}",
                f"              mgmt_ip: {_yaml_str(node.mgmt_ip or node.ip)}",
                f"              role_desc: {_yaml_str(role_desc)}",
            ]
        )
        if node.bmc_ip:
            lines.append(f"              bmc_ip: {_yaml_str(node.bmc_ip)}")

    lines.extend(
        [
            "",
            "        pxe_targets:",
            "          hosts:",
        ]
    )

    for node in targets:
        user_expr = node.user if node.user else "{{ target_ssh_user | default('debian') }}"
        lines.append(f"            {node.node_id}:")
        if node.ip_mode == "static" and node.ip:
            lines.append(f"              ansible_host: {node.ip}")
        else:
            lines.append('              ip_mode: "dhcp"')
        lines.extend(
            [
                f"              ansible_user: {_yaml_str(user_expr)}",
                f"              node_id: {node.node_id}",
                f"              cluster_hostname: {node.hostname}",
                f"              mac: {_yaml_str(node.mac)}",
                f"              cpus: {node.cpus}",
                f"              ram_gb: {node.ram_gb}",
                f"              disk_gb: {node.disk_gb}",
                f"              boot_mode: {node.boot_mode}",
            ]
        )
        if node.root_device:
            lines.extend(
                [
                    "              root_device:",
                    (f"                name: {_yaml_str(node.root_device)}" if "=" not in node.root_device else
                     "                %s: %s" % (node.root_device.split("=")[0], _yaml_str(node.root_device.split("=")[1]))),
                ]
            )
        if node.bmc_ip:
            lines.append(f"              bmc_ip: {_yaml_str(node.bmc_ip)}")
        if node.password_hash:
            lines.append(f"              target_user_password_hash: {_yaml_str(node.password_hash)}")
        if node.image:
            lines.append(f"              ironic_image: {_yaml_str(node.image)}")

    return "\n".join(lines) + "\n"


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Valida un CSV de nodos y genera el inventario generated.yml para Ansible."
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
        help="Entorno destino para generated.yml cuando no se indica --output (default: prod)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Ruta personalizada de salida para generated.yml (opcional)",
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        default=DEFAULT_ENV,
        help="Archivo .env opcional para fallback de contraseña (default: .env si existe)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Solo valida el CSV y muestra un resumen sin escribir archivos",
    )
    parser.add_argument(
        "--allow-low-spec",
        action="store_true",
        help="Permite nodos pxe_target con ram_gb < 4 o disk_gb < 28 (útil solo para Netboot sin Ironic)",
    )
    parser.add_argument(
        "--print-schema",
        action="store_true",
        help="Muestra la documentación de ubicación y columnas del CSV y sale",
    )
    return parser


def load_target_group_vars(target: str) -> dict:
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


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    if args.print_schema:
        print(SCHEMA_HELP)
        return 0

    csv_path = args.csv.resolve()
    output_path = (
        args.output.absolute()
        if args.output is not None
        else (REPO_ROOT / "inventory" / args.target / "generated.yml")
    )

    try:
        records = load_and_validate_csv(
            csv_path,
            allow_low_spec=args.allow_low_spec,
            env_path=args.env_file.resolve() if args.env_file else None,
        )
        validate_network(records, load_target_group_vars(args.target))
    except CSVValidationError as exc:
        print("ERROR: Validación del CSV fallida:", file=sys.stderr)
        for err in exc.errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    try:
        csv_label = str(csv_path.relative_to(REPO_ROOT))
    except ValueError:
        csv_label = str(csv_path)

    yaml_content = render_hosts_yaml(records, target=args.target, csv_label=csv_label)

    controllers = [r for r in records if r.role == "pxe_controller"]
    targets = [r for r in records if r.role == "pxe_target"]
    dhcp_count = sum(1 for r in targets if r.ip_mode == "dhcp")
    static_count = len(targets) - dhcp_count

    if args.check:
        print(
            f"[OK] CSV válido ({csv_label}): {len(controllers)} controlador(es), "
            f"{len(targets)} destino(s) [{static_count} IP fija, {dhcp_count} DHCP]. "
            f"Destino objetivo: {output_path}"
        )
        return 0

    output_path.parent.mkdir(parents=True, exist_ok=True)
    if output_path.resolve() in [(REPO_ROOT / "inventory" / env / "hosts.yml") for env in ("prod",)]:
        raise SystemExit("hosts.yml es un ejemplo versionado. Use generated.yml")
    with tempfile.NamedTemporaryFile(mode="w", dir=output_path.parent, delete=False, encoding="utf-8") as temp:
        temp.write(yaml_content)
    os.replace(temp.name, output_path)
    print(
        f"[OK] Inventario generado en {output_path} desde {csv_label} "
        f"({len(controllers)} controlador(es), {len(targets)} destino(s): "
        f"{static_count} IP fija, {dhcp_count} DHCP)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
