#!/usr/bin/env python3
"""Audita y aplica un perfil declarativo de BIOS vía Redfish en servidores Dell iDRAC.

Lee openstack/generated/nodes.json (respetando PILOT), .env (BMC_USERNAME,
BMC_PASSWORD, REDFISH_VERIFY_CA) y openstack/idrac_bios_profile.yml.
Omite limpiamente ([SKIP]) nodos manual-management/ipmi y emuladores sin /Bios.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import ssl
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_NODES_JSON = REPO_ROOT / "openstack" / "generated" / "nodes.json"
DEFAULT_PROFILE = REPO_ROOT / "openstack" / "idrac_bios_profile.yml"
DEFAULT_ENV = REPO_ROOT / ".env"
DELL_JOBS_URI = "/redfish/v1/Managers/iDRAC.Embedded.1/Jobs"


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


def load_bios_profile(profile_path: Path) -> dict[str, Any]:
    if not profile_path.is_file():
        raise FileNotFoundError(f"No se encontró el perfil de BIOS: {profile_path}")
    data = yaml.safe_load(profile_path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict) or not isinstance(data.get("attributes"), dict) or not data["attributes"]:
        raise ValueError(f"Perfil de BIOS inválido en {profile_path}: se requiere clave 'attributes' no vacía.")
    return dict(data["attributes"])


def select_nodes(nodes: list[dict[str, Any]], pilot: str) -> list[dict[str, Any]]:
    pilot_clean = pilot.strip()
    if not pilot_clean:
        return list(nodes)
    wanted = [item.strip() for item in pilot_clean.split(",") if item.strip()]
    wanted_set = set(wanted)
    selected = [
        n for n in nodes
        if n.get("node_id") in wanted_set or n.get("hostname") in wanted_set
    ]
    matched_tokens: set[str] = set()
    for n in selected:
        if n.get("node_id") in wanted_set:
            matched_tokens.add(str(n["node_id"]))
        if n.get("hostname") in wanted_set:
            matched_tokens.add(str(n["hostname"]))
    missing = sorted(wanted_set - matched_tokens)
    if missing:
        raise ValueError(f"PILOT contiene nodos inexistentes en nodes.json: {', '.join(missing)}")
    return selected


def build_base_url(bmc_ip: str) -> str:
    cleaned = bmc_ip.strip()
    if cleaned.startswith(("http://", "https://")):
        return cleaned.rstrip("/")
    return f"https://{cleaned}"


def build_ssl_context(base_url: str, verify_ca: bool) -> ssl.SSLContext | None:
    if not base_url.startswith("https://"):
        return None
    if verify_ca:
        return ssl.create_default_context()
    return ssl._create_unverified_context()


def redfish_request(
    base_url: str,
    path: str,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    username: str = "",
    password: str = "",
    ssl_context: ssl.SSLContext | None = None,
    timeout: int = 30,
) -> tuple[int, dict[str, Any]]:
    url = f"{base_url.rstrip('/')}/{path.lstrip('/')}"
    headers: dict[str, str] = {"Accept": "application/json"}
    data: bytes | None = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if username or password:
        token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
        headers["Authorization"] = f"Basic {token}"

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, context=ssl_context, timeout=timeout) as resp:
        status = getattr(resp, "status", resp.getcode())
        raw_body = resp.read().decode("utf-8", errors="replace").strip()
        if not raw_body:
            return status, {}
        try:
            parsed = json.loads(raw_body)
        except json.JSONDecodeError:
            parsed = {"raw": raw_body}
        return status, parsed if isinstance(parsed, dict) else {"data": parsed}


def resolve_system_path(
    base_url: str,
    bmc_system_id: str,
    username: str,
    password: str,
    ssl_context: ssl.SSLContext | None,
    timeout: int,
) -> str:
    cleaned = bmc_system_id.strip()
    if cleaned:
        return cleaned if cleaned.startswith("/") else f"/redfish/v1/Systems/{cleaned}"

    _, systems_data = redfish_request(
        base_url,
        "/redfish/v1/Systems",
        method="GET",
        username=username,
        password=password,
        ssl_context=ssl_context,
        timeout=timeout,
    )
    members = systems_data.get("Members") or []
    if not members or not isinstance(members[0], dict) or not members[0].get("@odata.id"):
        raise ValueError(f"No se encontraron miembros en {base_url}/redfish/v1/Systems")
    return str(members[0]["@odata.id"])


def process_node(
    node: dict[str, Any],
    desired_attributes: dict[str, Any],
    username: str,
    password: str,
    verify_ca: bool,
    check_only: bool,
    reboot: bool,
    timeout: int,
) -> str:
    name = str(node.get("hostname") or node.get("node_id") or "unknown").strip()
    driver = str(node.get("driver") or "manual-management").strip().lower()

    if driver not in {"redfish", "idrac"}:
        print(f"[SKIP] {name}: driver='{driver}' (no requiere configuración BIOS Redfish).")
        return "skipped"

    bmc_ip = str(node.get("bmc_ip") or "").strip()
    if not bmc_ip:
        raise ValueError(f"{name}: driver='{driver}' pero bmc_ip está vacío en nodes.json.")

    base_url = build_base_url(bmc_ip)
    ssl_context = build_ssl_context(base_url, verify_ca)
    system_path = resolve_system_path(
        base_url=base_url,
        bmc_system_id=str(node.get("bmc_system_id") or ""),
        username=username,
        password=password,
        ssl_context=ssl_context,
        timeout=timeout,
    )

    bios_path = f"{system_path.rstrip('/')}/Bios"
    try:
        _, bios_data = redfish_request(
            base_url,
            bios_path,
            method="GET",
            username=username,
            password=password,
            ssl_context=ssl_context,
            timeout=timeout,
        )
    except urllib.error.HTTPError as exc:
        if exc.code in {404, 501}:
            print(
                f"[SKIP] {name}: endpoint {bios_path} no disponible "
                f"(HTTP {exc.code}; p. ej. sushy-emulator)."
            )
            return "skipped"
        raise

    current_attrs = bios_data.get("Attributes")
    if not isinstance(current_attrs, dict):
        print(f"[SKIP] {name}: {bios_path} no expone objeto 'Attributes'.")
        return "skipped"

    diff: dict[str, Any] = {}
    for attr_key, desired_val in desired_attributes.items():
        if current_attrs.get(attr_key) != desired_val:
            diff[attr_key] = desired_val

    if not diff:
        print(f"[OK] {name}: BIOS ya cumple con el perfil declarado (sin cambios).")
        return "ok"

    if check_only:
        print(f"[DIFF] {name}: {len(diff)} atributo(s) pendiente(s) (--check, sin aplicar):")
        for attr_key, desired_val in diff.items():
            print(f"    - {attr_key}: {current_attrs.get(attr_key)!r} -> {desired_val!r}")
        return "diff"

    settings_obj = (bios_data.get("@Redfish.Settings") or {}).get("SettingsObject") or {}
    settings_uri = str(settings_obj.get("@odata.id") or f"{bios_path}/Settings")

    redfish_request(
        base_url,
        settings_uri,
        method="PATCH",
        payload={"Attributes": diff},
        username=username,
        password=password,
        ssl_context=ssl_context,
        timeout=timeout,
    )
    print(f"[APPLY] {name}: PATCH {settings_uri} aplicado ({len(diff)} atributo(s)).")

    # Crear Dell Config Job si el endpoint de Jobs de iDRAC existe
    jobs_available = False
    try:
        redfish_request(
            base_url,
            DELL_JOBS_URI,
            method="GET",
            username=username,
            password=password,
            ssl_context=ssl_context,
            timeout=timeout,
        )
        jobs_available = True
    except urllib.error.HTTPError as exc:
        if exc.code in {404, 405, 501}:
            print(f"[INFO] {name}: {DELL_JOBS_URI} no disponible (HTTP {exc.code}); omitiendo Config Job.")
        else:
            raise

    if jobs_available:
        redfish_request(
            base_url,
            DELL_JOBS_URI,
            method="POST",
            payload={"TargetSettingsURI": settings_uri},
            username=username,
            password=password,
            ssl_context=ssl_context,
            timeout=timeout,
        )
        print(f"[JOB] {name}: Dell Config Job creado en {DELL_JOBS_URI}.")

    if reboot:
        reset_uri = f"{system_path.rstrip('/')}/Actions/ComputerSystem.Reset"
        try:
            redfish_request(
                base_url,
                reset_uri,
                method="POST",
                payload={"ResetType": "GracefulRestart"},
                username=username,
                password=password,
                ssl_context=ssl_context,
                timeout=timeout,
            )
            print(f"[REBOOT] {name}: GracefulRestart solicitado vía Redfish.")
        except urllib.error.HTTPError:
            redfish_request(
                base_url,
                reset_uri,
                method="POST",
                payload={"ResetType": "ForceRestart"},
                username=username,
                password=password,
                ssl_context=ssl_context,
                timeout=timeout,
            )
            print(f"[REBOOT] {name}: ForceRestart solicitado vía Redfish.")

    return "applied"


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Audita y aplica el perfil declarativo de BIOS vía Redfish en servidores Dell iDRAC."
    )
    parser.add_argument(
        "--nodes-json",
        type=Path,
        default=DEFAULT_NODES_JSON,
        help="Ruta a openstack/generated/nodes.json",
    )
    parser.add_argument(
        "--profile",
        type=Path,
        default=DEFAULT_PROFILE,
        help="Ruta al perfil YAML de atributos BIOS (default: openstack/idrac_bios_profile.yml)",
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        default=DEFAULT_ENV,
        help="Archivo .env con BMC_USERNAME, BMC_PASSWORD y REDFISH_VERIFY_CA (default: .env)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Modo auditoría: solo compara y muestra diferencias sin aplicar cambios",
    )
    parser.add_argument(
        "--reboot",
        action="store_true",
        help="Solicita reinicio Redfish (GracefulRestart/ForceRestart) tras crear el Config Job",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=30,
        help="Timeout HTTP en segundos para peticiones Redfish (default: 30)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    nodes_json_path = args.nodes_json.resolve()
    if not nodes_json_path.is_file():
        print(f"ERROR: No existe {nodes_json_path}. Ejecuta primero: make kolla-sync", file=sys.stderr)
        return 1

    try:
        nodes_data = json.loads(nodes_json_path.read_text(encoding="utf-8"))
        desired_attributes = load_bios_profile(args.profile.resolve())
        selected = select_nodes(nodes_data.get("nodes") or [], os.getenv("PILOT", ""))
    except (OSError, ValueError, json.JSONDecodeError, yaml.YAMLError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if not selected:
        print("[SKIP] No hay nodos destino en nodes.json.")
        return 0

    env_vars = load_env_file(args.env_file.resolve() if args.env_file else None)
    bmc_username = os.environ.get("BMC_USERNAME") or env_vars.get("BMC_USERNAME", "")
    bmc_password = os.environ.get("BMC_PASSWORD") or env_vars.get("BMC_PASSWORD", "")

    raw_verify_ca = os.environ.get("REDFISH_VERIFY_CA")
    if raw_verify_ca is None or not raw_verify_ca.strip():
        raw_verify_ca = env_vars.get("REDFISH_VERIFY_CA", "")
    if raw_verify_ca.strip():
        verify_ca = raw_verify_ca.strip().lower() in {"1", "true", "yes"}
    else:
        verify_ca = bool((nodes_data.get("network") or {}).get("redfish_verify_ca", False))

    errors = 0
    for node in selected:
        name = str(node.get("hostname") or node.get("node_id") or "unknown").strip()
        try:
            process_node(
                node=node,
                desired_attributes=desired_attributes,
                username=bmc_username,
                password=bmc_password,
                verify_ca=verify_ca,
                check_only=args.check,
                reboot=args.reboot,
                timeout=args.timeout,
            )
        except (urllib.error.URLError, urllib.error.HTTPError, ValueError, OSError) as exc:
            print(f"ERROR: {name}: fallo al configurar BIOS Redfish: {exc}", file=sys.stderr)
            errors += 1

    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
