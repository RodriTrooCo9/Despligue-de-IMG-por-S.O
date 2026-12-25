#!/usr/bin/env bash
# ==============================================================================
# SCRIPT GENERADOR DE CONFIGDRIVE (config-2) Y NOCLOUD SOLO PARA SO BASE
# Genera volúmenes ISO con metadatos para inyección Zero-Touch bare-metal/VM.
#
# Uso: ./cloud-init/scripts/generate_configdrive.sh <HOSTNAME_O_ID>
# ==============================================================================

set -Eeuo pipefail

TARGET_NODE="${1:-}"
if [[ -z "${TARGET_NODE}" ]]; then
    echo "Uso: $0 <hostname_o_id>" >&2
    exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
NODES_CSV="${REPO_DIR}/inventory/nodes.csv"

if [[ ! -f "${NODES_CSV}" ]]; then
    echo "ERROR: No se encontró inventario en ${NODES_CSV}" >&2
    exit 1
fi

umask 077
values="$(python3 "$REPO_DIR/scripts/targets.py" iso "$NODES_CSV" "$TARGET_NODE")"
mapfile -t fields <<<"$values"
NODE_NAME="${fields[0]}"
NODE_MAC="${fields[1]}"
NODE_IP="${fields[2]}"
NODE_CSV_USER="${fields[3]}"
NODE_CSV_PASSWORD="${fields[4]}"

if [[ -f "$REPO_DIR/.env" ]]; then
    defaults="$(PYTHONPATH="$REPO_DIR/scripts" python3 - "$REPO_DIR/.env" <<'PYENV'
from pathlib import Path
import sys
from sync_inventory_from_csv import load_env_file
for key, value in load_env_file(Path(sys.argv[1])).items():
    if key in {"PROVISIONING_DOMAIN", "NETMASK", "GATEWAY_IP", "DNS_IP", "ADMIN_USER",
               "TARGET_USER_PASSWORD_HASH", "TARGET_USER_PASSWORD", "SSH_PWAUTH", "SSH_PUB_KEY"}:
        print(key + "=" + value)
PYENV
)"
    while IFS='=' read -r key value; do
        if [[ -n "$key" && ! -v "$key" ]]; then
            printf -v "$key" '%s' "$value"
        fi
    done <<<"$defaults"
fi

PROVISIONING_DOMAIN="${PROVISIONING_DOMAIN:-baremetal.local}"
NETMASK="${NETMASK:-${fields[5]}}"
GATEWAY_IP="${GATEWAY_IP-${fields[6]}}"
DNS_IP="${DNS_IP-${fields[7]}}"
ADMIN_USER="${NODE_CSV_USER:-${ADMIN_USER:-debian}}"
TARGET_USER_PASSWORD_HASH="${TARGET_USER_PASSWORD_HASH:-}"
TARGET_USER_PASSWORD="${TARGET_USER_PASSWORD:-}"
SSH_PWAUTH="${SSH_PWAUTH:-false}"
SSH_PWAUTH="${SSH_PWAUTH,,}"

case "${SSH_PWAUTH}" in
    true|false) ;;
    *)
        echo "ERROR: Valor inválido para SSH_PWAUTH='${SSH_PWAUTH}' (use 'true' o 'false')." >&2
        exit 1
        ;;
esac

SSH_PUB_KEY="${SSH_PUB_KEY:-}"
hash_password_sha512() {
    local plain="$1"
    if command -v openssl >/dev/null 2>&1; then
        printf '%s' "${plain}" | openssl passwd -6 -stdin
        return 0
    elif command -v mkpasswd >/dev/null 2>&1; then
        printf '%s\n' "${plain}" | mkpasswd -m sha-512 -s
        return 0
    elif command -v python3 >/dev/null 2>&1 && python3 -c "import crypt" >/dev/null 2>&1; then
        TARGET_PLAIN_PW="${plain}" python3 -c '
import crypt, os
print(crypt.crypt(os.environ["TARGET_PLAIN_PW"], crypt.mksalt(crypt.METHOD_SHA512)))
'
        return 0
    else
        echo "ERROR: No se encontró una herramienta compatible (openssl passwd -6, mkpasswd o python3 crypt) para generar el hash SHA-512 de TARGET_USER_PASSWORD." >&2
        return 1
    fi
}

json_escape() {
    local val="$1"
    if command -v python3 >/dev/null 2>&1; then
        python3 -c 'import json,sys; print(json.dumps(sys.argv[1]))' "${val}"
    elif command -v jq >/dev/null 2>&1; then
        printf '%s' "${val}" | jq -Rs .
    else
        val="${val//\\/\\\\}"
        val="${val//\"/\\\"}"
        val="${val//$'\t'/\\t}"
        val="${val//$'\r'/\\r}"
        val="${val//$'\n'/\\n}"
        printf '"%s"\n' "${val}"
    fi
}

if [[ -n "${NODE_CSV_PASSWORD}" ]]; then
    if [[ "${NODE_CSV_PASSWORD}" =~ ^\$(6|y|5)\$ ]]; then
        TARGET_USER_PASSWORD_HASH="${NODE_CSV_PASSWORD}"
    else
        TARGET_USER_PASSWORD_HASH="$(hash_password_sha512 "${NODE_CSV_PASSWORD}")"
    fi
elif [[ -z "${TARGET_USER_PASSWORD_HASH}" && -n "${TARGET_USER_PASSWORD}" ]]; then
    TARGET_USER_PASSWORD_HASH="$(hash_password_sha512 "${TARGET_USER_PASSWORD}")"
fi

if [[ -z "${SSH_PUB_KEY}" && "$SSH_PWAUTH" != true ]]; then
    echo "ERROR: Para acceso SSH se requiere al menos una credencial (SSH_PUB_KEY o TARGET_USER_PASSWORD_HASH / TARGET_USER_PASSWORD)." >&2
    exit 1
fi

if [[ "${SSH_PWAUTH}" == "true" && -z "${TARGET_USER_PASSWORD_HASH}" ]]; then
    echo "ERROR: SSH_PWAUTH=true requiere definir TARGET_USER_PASSWORD_HASH o TARGET_USER_PASSWORD." >&2
    exit 1
fi

work="$(mktemp -d)"
OUTPUT_DIR="$work/data"
trap 'rm -rf -- "$OUTPUT_DIR"' EXIT
mkdir -p "${OUTPUT_DIR}/openstack/latest"

UUID_JSON="$(json_escape "node-${NODE_NAME}-baremetal")"
FQDN_JSON="$(json_escape "${NODE_NAME}.${PROVISIONING_DOMAIN}")"
NODE_NAME_JSON="$(json_escape "${NODE_NAME}")"
ADMIN_USER_JSON="$(json_escape "${ADMIN_USER}")"

# 1. meta_data.json
if [[ -n "${SSH_PUB_KEY}" ]]; then
    SSH_PUB_KEY_JSON="$(json_escape "${SSH_PUB_KEY}")"
    cat > "${OUTPUT_DIR}/openstack/latest/meta_data.json" << EOF
{
  "uuid": ${UUID_JSON},
  "hostname": ${FQDN_JSON},
  "name": ${NODE_NAME_JSON},
  "public_keys": {
    "admin": ${SSH_PUB_KEY_JSON}
  }
}
EOF
else
    SSH_PUB_KEY_JSON=""
    cat > "${OUTPUT_DIR}/openstack/latest/meta_data.json" << EOF
{
  "uuid": ${UUID_JSON},
  "hostname": ${FQDN_JSON},
  "name": ${NODE_NAME_JSON}
}
EOF
fi

# 2. network_data.json
NODE_IP_LOWER="${NODE_IP,,}"
if [[ -z "${NODE_IP}" || "${NODE_IP_LOWER}" == "dhcp" ]]; then
    cat > "${OUTPUT_DIR}/openstack/latest/network_data.json" << EOF
{
  "links": [
    { "id": "eth0", "type": "phy", "ethernet_mac_address": "${NODE_MAC}" }
  ],
  "networks": [
    {
      "id": "provisioning-lan",
      "type": "ipv4_dhcp",
      "link": "eth0"
    }
  ]
}
EOF
else
    ROUTES_JSON=""
    if [[ -n "${GATEWAY_IP}" ]]; then
        GATEWAY_JSON="$(json_escape "${GATEWAY_IP}")"
        ROUTES_JSON="$(cat << EOF
,
      "routes": [
        { "network": "0.0.0.0", "netmask": "0.0.0.0", "gateway": ${GATEWAY_JSON} }
      ]
EOF
)"
    fi

    SERVICES_JSON=""
    if [[ -n "${DNS_IP}" ]]; then
        DNS_JSON="$(json_escape "${DNS_IP}")"
        SERVICES_JSON="$(cat << EOF
,
  "services": [
    { "type": "dns", "address": ${DNS_JSON} }
  ]
EOF
)"
    fi

    NODE_IP_JSON="$(json_escape "${NODE_IP}")"
    NETMASK_JSON="$(json_escape "${NETMASK}")"
    cat > "${OUTPUT_DIR}/openstack/latest/network_data.json" << EOF
{
  "links": [
    { "id": "eth0", "type": "phy", "ethernet_mac_address": "${NODE_MAC}" }
  ],
  "networks": [
    {
      "id": "provisioning-lan",
      "type": "ipv4",
      "link": "eth0",
      "ip_address": ${NODE_IP_JSON},
      "netmask": ${NETMASK_JSON}${ROUTES_JSON}
    }
  ]${SERVICES_JSON}
}
EOF
fi

# 3. user_data (#cloud-config) - Solo SO base + SSH + Python
{
    cat << EOF
#cloud-config
hostname: ${NODE_NAME_JSON}
fqdn: ${FQDN_JSON}
manage_etc_hosts: true
package_update: true
ssh_pwauth: ${SSH_PWAUTH}
users:
  - name: ${ADMIN_USER_JSON}
    gecos: System Admin
    sudo: ALL=(ALL) NOPASSWD:ALL
    groups: sudo, adm
    shell: /bin/bash
EOF

    if [[ -n "${TARGET_USER_PASSWORD_HASH}" ]]; then
        PW_HASH_JSON="$(json_escape "${TARGET_USER_PASSWORD_HASH}")"
        cat << EOF
    lock_passwd: false
    passwd: ${PW_HASH_JSON}
EOF
    else
        cat << EOF
    lock_passwd: true
EOF
    fi

    if [[ -n "${SSH_PUB_KEY}" ]]; then
        cat << EOF
    ssh_authorized_keys:
      - ${SSH_PUB_KEY_JSON}
EOF
    fi

    cat << 'EOF'

packages:
  - curl
  - openssh-server
  - python3
  - qemu-guest-agent

runcmd:
  - systemctl enable --now ssh
EOF
} > "${OUTPUT_DIR}/openstack/latest/user_data"

# 4. Generar imagen ISO con etiqueta config-2
ISO_IMG="$work/${NODE_NAME}-configdrive.iso"
if command -v xorriso >/dev/null 2>&1; then
    xorriso -as genisoimage -R -V config-2 -o "${ISO_IMG}" "${OUTPUT_DIR}" >/dev/null 2>&1
elif command -v mkisofs >/dev/null 2>&1; then
    mkisofs -R -V config-2 -o "${ISO_IMG}" "${OUTPUT_DIR}" >/dev/null 2>&1
elif command -v genisoimage >/dev/null 2>&1; then
    genisoimage -R -V config-2 -o "${ISO_IMG}" "${OUTPUT_DIR}" >/dev/null 2>&1
else
    echo "ERROR: Instale xorriso, mkisofs o genisoimage." >&2
    exit 1
fi
[[ -s "${ISO_IMG}" ]] || { echo "ERROR: No se generó la ISO." >&2; exit 1; }

echo "[OK] ConfigDrive generado exitosamente para ${NODE_NAME}: ${ISO_IMG}"
