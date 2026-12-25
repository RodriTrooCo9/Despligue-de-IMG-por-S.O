#!/usr/bin/env bash
# ==============================================================================
# Opción 3: Despliegue masivo de SO en nodos Kolla Ironic usando imágenes Glance
# Genera config-drive cloud-init (meta_data.json, network_data.json, user_data)
# en un directorio temporal chmod 0700 que se limpia automáticamente al salir.
# ==============================================================================
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
OPENRC="${REPO_ROOT}/openstack/secrets/admin-openrc.sh"
NODES_JSON="${REPO_ROOT}/openstack/generated/nodes.json"
DEFAULT_IMAGE="debian-13-amd64"
DEFAULT_ROOT_GB="20"

usage() {
  cat <<'EOF'
Uso: deploy_os.sh [opciones]

Opciones:
  --openrc <ruta>        Archivo admin-openrc.sh (default: openstack/secrets/admin-openrc.sh)
  --nodes-json <ruta>    Manifiesto nodes.json (default: openstack/generated/nodes.json)
  --root-gb <entero>     Tamaño raíz por defecto en GB (default: 20)
  -h, --help             Muestra esta ayuda
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --openrc)
      OPENRC="$2"
      shift 2
      ;;
    --nodes-json)
      NODES_JSON="$2"
      shift 2
      ;;
    --root-gb)
      DEFAULT_ROOT_GB="$2"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "ERROR: Argumento desconocido: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

fail() {
  echo "ERROR: $*" >&2
  exit 1
}

if [[ "$NODES_JSON" -ef "$REPO_ROOT/openstack/generated/nodes.json" ]]; then
  "$REPO_ROOT/scripts/kolla/check_generated.sh"
fi

if [[ -z "${OS_CLOUD:-}" ]]; then
  [[ -f "$OPENRC" ]] || fail "No se encontró ${OPENRC} y OS_CLOUD no está definido."
  if grep -q 'CHANGEME_' "$OPENRC"; then
    fail "${OPENRC} todavía contiene valores CHANGEME_."
  fi
  # shellcheck source=/dev/null
  source "$OPENRC"
fi

source "$REPO_ROOT/scripts/kolla/system_scope.sh"
command -v openstack >/dev/null 2>&1 || fail "No se encontró el CLI 'openstack' en PATH."
command -v python3 >/dev/null 2>&1 || fail "No se encontró 'python3' en PATH."
[[ -f "$NODES_JSON" ]] || fail "No existe ${NODES_JSON}. Ejecuta primero: make kolla-sync"

TMP_DIR="$(mktemp -d)"
chmod 0700 "$TMP_DIR"
trap 'rm -rf "$TMP_DIR"' EXIT

guard="$REPO_ROOT/ansible/roles/ironic/files/fleet.py"
python3 "$guard" --select <"$NODES_JSON" >"$TMP_DIR/selected.json"
NODES_JSON="$TMP_DIR/selected.json"
kolla_system python3 "$guard" --kolla <"$NODES_JSON" >"$TMP_DIR/ids.json"
declare -A IDS
NODE_LIST="$(
  python3 - "$NODES_JSON" "$DEFAULT_IMAGE" "$DEFAULT_ROOT_GB" <<'PY'
import json
import sys

with open(sys.argv[1], "r", encoding="utf-8") as fh:
    data = json.load(fh)

default_img = (data.get("network") or {}).get("default_image") or sys.argv[2]
default_root_gb = int(sys.argv[3])
nodes = data.get("nodes") or []
if not nodes:
    raise SystemExit("nodes.json no contiene nodos destino.")

for idx, n in enumerate(nodes):
    name = (n.get("hostname") or n.get("node_id") or "").strip()
    img = (n.get("image") or default_img).strip()
    local_gb = int(n.get("local_gb") or max(int(n.get("disk_gb") or 30) - 8, 1))
    root_gb = min(int(n.get("root_gb") or default_root_gb), local_gb)
    print(f"{idx}\t{name}\t{img}\t{root_gb}")
PY
)"

declare -A IMAGE_UUID_CACHE=()

while IFS=$'\t' read -r NODE_IDX NODE_NAME IMAGE_NAME ROOT_GB; do
  [[ -n "$NODE_NAME" ]] || continue

  if [[ -z "${IMAGE_UUID_CACHE[$IMAGE_NAME]+x}" ]]; then
    IMG_UUID="$(openstack image show "$IMAGE_NAME" -f value -c id 2>/dev/null || true)"
    [[ -n "$IMG_UUID" ]] || fail "Imagen '${IMAGE_NAME}' no encontrada en Glance para nodo '${NODE_NAME}'. Ejecuta: make kolla-images"
    [[ "$(openstack image show "$IMG_UUID" -f value -c status)" == active ]] || fail "Imagen inactiva: $IMAGE_NAME"
    IMAGE_UUID_CACHE["$IMAGE_NAME"]="$IMG_UUID"
  fi
  IMAGE_UUID="${IMAGE_UUID_CACHE[$IMAGE_NAME]}"

  NODE_UUID="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))[sys.argv[2]])' "$TMP_DIR/ids.json" "$NODE_NAME")"
  IDS[$NODE_NAME]="$NODE_UUID"
  NODE_TMP="${TMP_DIR}/${NODE_NAME}"
  mkdir -p "$NODE_TMP"
  chmod 0700 "$NODE_TMP"

  python3 - "$NODES_JSON" "$NODE_IDX" "$NODE_UUID" "$NODE_TMP" <<'PY'
import json
import os
import sys

nodes_json_path, idx_str, node_uuid, out_dir = sys.argv[1:5]
with open(nodes_json_path, "r", encoding="utf-8") as fh:
    data = json.load(fh)

net = data.get("network") or {}
node = (data.get("nodes") or [])[int(idx_str)]

hostname = (node.get("hostname") or node.get("node_id") or "node").strip()
domain = (net.get("provisioning_domain") or "baremetal.local").strip()
fqdn = f"{hostname}.{domain}" if domain else hostname
user = (node.get("user") or "debian").strip()
mac = (node.get("mac") or "").strip().lower()
static_ip = (node.get("ip") or "").strip()
ip_mode = (node.get("ip_mode") or ("static" if static_ip else "dhcp")).strip().lower()
netmask = (net.get("pxe_netmask") or "255.255.255.0").strip()
gateway = (net.get("pxe_gateway") or "").strip()
dns = (net.get("pxe_dns") or "").strip()
pw_hash = (node.get("password_hash") or "").strip()
ssh_pwauth = bool(net.get("target_ssh_pwauth", False))

ssh_pubkey = (node.get("ssh_pubkey") or "").strip()
if not ssh_pubkey:
    pubkey_file = (net.get("ironic_ssh_pubkey_file") or "").strip()
    if pubkey_file:
        expanded = os.path.expanduser(pubkey_file)
        if os.path.isfile(expanded):
            with open(expanded, "r", encoding="utf-8") as pfh:
                ssh_pubkey = pfh.read().strip()

if not ssh_pubkey and not (pw_hash and ssh_pwauth):
    raise SystemExit(
        f"Nodo '{hostname}' sin credenciales: configura ironic_ssh_pubkey_file o password en inventory/nodes.csv."
    )
if ssh_pwauth and not pw_hash:
    raise SystemExit(
        f"Nodo '{hostname}': target_ssh_pwauth=true requiere password_hash definido."
    )

meta_data = {
    "uuid": node_uuid,
    "hostname": hostname,
    "name": hostname,
}
if ssh_pubkey:
    meta_data["public_keys"] = {"0": ssh_pubkey}

if ip_mode == "static" and static_ip:
    net_entry = {
        "id": "network0",
        "type": "ipv4",
        "link": "eth0",
        "ip_address": static_ip,
        "netmask": netmask,
    }
    if gateway:
        net_entry["routes"] = [
            {"network": "0.0.0.0", "netmask": "0.0.0.0", "gateway": gateway}
        ]
else:
    net_entry = {
        "id": "network0",
        "type": "ipv4_dhcp",
        "link": "eth0",
    }

network_data = {
    "links": [{"id": "eth0", "type": "phy", "ethernet_mac_address": mac}],
    "networks": [net_entry],
}
if dns:
    network_data["services"] = [{"type": "dns", "address": dns}]

user_lines = [
    f"  - name: {json.dumps(user)}",
    '    sudo: "ALL=(ALL) NOPASSWD:ALL"',
    "    groups: sudo",
    "    shell: /bin/bash",
    f"    lock_passwd: {'false' if pw_hash else 'true'}",
]
if pw_hash:
    user_lines.append(f"    passwd: {json.dumps(pw_hash)}")
if ssh_pubkey:
    user_lines.append("    ssh_authorized_keys:")
    user_lines.append(f"      - {json.dumps(ssh_pubkey)}")

user_data = (
    "#cloud-config\n"
    f"hostname: {json.dumps(hostname)}\n"
    f"fqdn: {json.dumps(fqdn)}\n"
    "manage_etc_hosts: true\n"
    f"ssh_pwauth: {'true' if ssh_pwauth else 'false'}\n"
    "users:\n"
    + "\n".join(user_lines)
    + "\n"
)
packages = net.get("ironic_extra_packages", ["qemu-guest-agent", "python3"])
if not isinstance(packages, list) or not all(isinstance(pkg, str) for pkg in packages):
    raise SystemExit("ironic_extra_packages debe ser una lista de paquetes")
if packages:
    user_data += "package_update: true\npackages: " + json.dumps(packages) + "\n"
else:
    user_data += "package_update: false\n"

with open(os.path.join(out_dir, "meta_data.json"), "w", encoding="utf-8") as fh:
    json.dump(meta_data, fh, indent=2)
with open(os.path.join(out_dir, "network_data.json"), "w", encoding="utf-8") as fh:
    json.dump(network_data, fh, indent=2)
with open(os.path.join(out_dir, "user_data"), "w", encoding="utf-8") as fh:
    fh.write(user_data)

configdrive_payload = {
    "meta_data": meta_data,
    "network_data": network_data,
    "user_data": user_data,
}
cfg_path = os.path.join(out_dir, "configdrive.json")
with open(cfg_path, "w", encoding="utf-8") as fh:
    json.dump(configdrive_payload, fh, indent=2)
os.chmod(cfg_path, 0o600)
PY

done <<< "$NODE_LIST"

while IFS=$'\t' read -r _ NODE_NAME IMAGE_NAME ROOT_GB; do
  NODE_TMP="$TMP_DIR/$NODE_NAME"
  NODE_UUID="${IDS[$NODE_NAME]}"
  IMAGE_UUID="${IMAGE_UUID_CACHE[$IMAGE_NAME]}"
  STATE="$(kolla_system openstack baremetal node show "$NODE_UUID" -f value -c provision_state)"
  if [[ "$STATE" == "deploy failed" ]]; then
    kolla_system openstack baremetal node undeploy "$NODE_UUID" --wait 60
    STATE="$(kolla_system openstack baremetal node show "$NODE_UUID" -f value -c provision_state)"
  fi
  [[ "$STATE" == available ]] || fail "Estado inesperado: $NODE_NAME $STATE"
  echo "==> Desplegando '${NODE_NAME}' con imagen '${IMAGE_NAME}' (Glance UUID: ${IMAGE_UUID}, root_gb=${ROOT_GB})..."
  kolla_system openstack baremetal node set "$NODE_UUID" \
    --instance-info "image_source=${IMAGE_UUID}" \
    --instance-info "root_gb=${ROOT_GB}"

  kolla_system openstack baremetal node deploy "$NODE_UUID" \
    --config-drive "${NODE_TMP}/configdrive.json"
done <<< "$NODE_LIST"

echo "==> Estado actual de la flota en Kolla Ironic:"
kolla_system openstack baremetal node list
kolla_system python3 "$guard" --kolla --wait "${IRONIC_WAIT_SECONDS:-1800}" <"$NODES_JSON"
