#!/usr/bin/env bash
# ==============================================================================
# Opción 3: Enrolamiento idempotente de nodos destino en OpenStack Kolla Ironic
# Flujo: create/set -> port (MAC minúscula) -> manage -> --no-automated-clean -> provide
# ==============================================================================
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
OPENRC="${REPO_ROOT}/openstack/secrets/admin-openrc.sh"
NODES_JSON="${REPO_ROOT}/openstack/generated/nodes.json"
ENV_FILE="${REPO_ROOT}/.env"
IPA_KERNEL_NAME="${IPA_KERNEL_NAME:-ipa-kernel}"
IPA_INITRAMFS_NAME="${IPA_INITRAMFS_NAME:-ipa-initramfs}"
DEFAULT_DRIVER="${KOLLA_IRONIC_DRIVER:-manual-management}"

usage() {
  cat <<'EOF'
Uso: enroll_nodes.sh [opciones]

Opciones:
  --openrc <ruta>        Archivo admin-openrc.sh (default: openstack/secrets/admin-openrc.sh)
  --nodes-json <ruta>    Manifiesto nodes.json (default: openstack/generated/nodes.json)
  --env-file <ruta>      Archivo .env con credenciales BMC (default: .env)
  --driver <nombre>      Hardware type por defecto en Ironic (default: manual-management)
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
    --env-file)
      ENV_FILE="$2"
      shift 2
      ;;
    --driver)
      DEFAULT_DRIVER="$2"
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

_PRESET_BMC_USERNAME="${BMC_USERNAME-}"
_PRESET_BMC_PASSWORD="${BMC_PASSWORD-}"
_PRESET_REDFISH_VERIFY_CA="${REDFISH_VERIFY_CA-}"
_PRESET_REDFISH_ALLOW_ANONYMOUS="${REDFISH_ALLOW_ANONYMOUS-}"

if [[ -f "$ENV_FILE" ]]; then
  # shellcheck source=/dev/null
  set -a
  source "$ENV_FILE"
  set +a
fi

[[ -n "$_PRESET_BMC_USERNAME" ]] && BMC_USERNAME="$_PRESET_BMC_USERNAME"
[[ -n "$_PRESET_BMC_PASSWORD" ]] && BMC_PASSWORD="$_PRESET_BMC_PASSWORD"
[[ -n "$_PRESET_REDFISH_VERIFY_CA" ]] && REDFISH_VERIFY_CA="$_PRESET_REDFISH_VERIFY_CA"
[[ -n "$_PRESET_REDFISH_ALLOW_ANONYMOUS" ]] && REDFISH_ALLOW_ANONYMOUS="$_PRESET_REDFISH_ALLOW_ANONYMOUS"

BMC_USERNAME="${BMC_USERNAME:-}"
BMC_PASSWORD="${BMC_PASSWORD:-}"
REDFISH_VERIFY_CA="${REDFISH_VERIFY_CA:-}"
REDFISH_ALLOW_ANONYMOUS="${REDFISH_ALLOW_ANONYMOUS:-false}"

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

echo "==> Resolviendo UUIDs de IPA en Glance (${IPA_KERNEL_NAME}, ${IPA_INITRAMFS_NAME})..."
IPA_KERNEL_UUID="$(openstack image show "$IPA_KERNEL_NAME" -f value -c id 2>/dev/null || true)"
IPA_INITRAMFS_UUID="$(openstack image show "$IPA_INITRAMFS_NAME" -f value -c id 2>/dev/null || true)"
[[ -n "$IPA_KERNEL_UUID" ]] || fail "No se encontró la imagen '${IPA_KERNEL_NAME}' en Glance. Ejecuta primero: make kolla-images"
[[ -n "$IPA_INITRAMFS_UUID" ]] || fail "No se encontró la imagen '${IPA_INITRAMFS_NAME}' en Glance. Ejecuta primero: make kolla-images"

echo "    ipa-kernel    = ${IPA_KERNEL_UUID}"
echo "    ipa-initramfs = ${IPA_INITRAMFS_UUID}"

guard="$REPO_ROOT/ansible/roles/ironic/files/fleet.py"
selection="$(mktemp)"
trap 'rm -f "$selection"' EXIT
python3 "$guard" --select <"$NODES_JSON" >"$selection"
NODES_JSON="$selection"
NODES_ROWS="$(
  python3 - "$NODES_JSON" "$DEFAULT_DRIVER" <<'PY'
import json
import sys

with open(sys.argv[1], "r", encoding="utf-8") as fh:
    data = json.load(fh)

default_driver = sys.argv[2].strip().lower() or "manual-management"
net_verify_ca = "true" if (data.get("network") or {}).get("redfish_verify_ca", False) else "false"
nodes = data.get("nodes") or []
if not nodes:
    raise SystemExit("nodes.json no contiene nodos destino (pxe_target).")

sep = "\x1f"
for n in nodes:
    name = (n.get("hostname") or n.get("node_id") or "").strip()
    mac = (n.get("mac") or "").strip().lower()
    cpus = int(n.get("cpus") or 2)
    ram_gb = int(n.get("ram_gb") or 4)
    memory_mb = ram_gb * 1024
    disk_gb = int(n.get("disk_gb") or 30)
    local_gb = int(n.get("local_gb") or max(disk_gb - 8, 1))
    boot_mode = (n.get("boot_mode") or "uefi").strip().lower()
    root_device = (n.get("root_device") or "").strip()
    driver = (n.get("driver") or default_driver).strip().lower()
    bmc_ip = (n.get("bmc_ip") or "").strip()
    bmc_system_id = (n.get("bmc_system_id") or "").strip()
    if not name or not mac:
        raise SystemExit(f"Nodo inválido en nodes.json: {n}")
    print(
        sep.join(
            [
                name,
                mac,
                str(cpus),
                str(memory_mb),
                str(local_gb),
                boot_mode,
                root_device,
                driver,
                bmc_ip,
                bmc_system_id,
                net_verify_ca,
            ]
        )
    )
PY
)"

while IFS=$'\x1f' read -r NODE_NAME NODE_MAC CPUS MEMORY_MB LOCAL_GB BOOT_MODE ROOT_DEVICE NODE_DRIVER NODE_BMC_IP NODE_BMC_SYSTEM_ID NET_VERIFY_CA; do
  [[ -n "$NODE_NAME" ]] || continue

  EFFECTIVE_VERIFY_CA="${REDFISH_VERIFY_CA:-$NET_VERIFY_CA}"
  EFFECTIVE_VERIFY_CA="${EFFECTIVE_VERIFY_CA:-false}"
  ALLOW_ANON="${REDFISH_ALLOW_ANONYMOUS,,}"

  CREATE_ARGS=(
    --driver "$NODE_DRIVER"
    --name "$NODE_NAME"
    --deploy-interface direct
    --boot-interface ipxe
    --network-interface noop
  )
  DRIVER_INFO_ARGS=()

  case "$NODE_DRIVER" in
    manual-management)
      CREATE_ARGS+=(
        --management-interface noop
        --power-interface fake
      )
      ;;
    redfish)
      [[ -n "$NODE_BMC_IP" ]] || fail "El nodo '${NODE_NAME}' usa driver 'redfish' pero bmc_ip está vacío."
      if [[ "$NODE_BMC_IP" == http://* || "$NODE_BMC_IP" == https://* ]]; then
        REDFISH_ADDRESS="$NODE_BMC_IP"
      else
        REDFISH_ADDRESS="https://${NODE_BMC_IP}"
      fi
      if [[ -z "$BMC_USERNAME" || -z "$BMC_PASSWORD" ]]; then
        if [[ "$REDFISH_ADDRESS" == http://* && "$ALLOW_ANON" == "true" ]]; then
          echo "    Aviso: '${NODE_NAME}' usa Redfish HTTP sin credenciales (REDFISH_ALLOW_ANONYMOUS=true)."
        else
          fail "El nodo '${NODE_NAME}' usa driver 'redfish' y requiere BMC_USERNAME y BMC_PASSWORD en .env."
        fi
      fi
      CREATE_ARGS+=(
        --power-interface redfish
        --management-interface redfish
        --bios-interface no-bios
      )
      DRIVER_INFO_ARGS+=(
        --driver-info "redfish_address=${REDFISH_ADDRESS}"
        --driver-info "redfish_verify_ca=${EFFECTIVE_VERIFY_CA}"
      )
      if [[ -n "$NODE_BMC_SYSTEM_ID" ]]; then
        DRIVER_INFO_ARGS+=(--driver-info "redfish_system_id=${NODE_BMC_SYSTEM_ID}")
      fi
      if [[ -n "$BMC_USERNAME" ]]; then
        DRIVER_INFO_ARGS+=(--driver-info "redfish_username=${BMC_USERNAME}")
      fi
      if [[ -n "$BMC_PASSWORD" ]]; then
        DRIVER_INFO_ARGS+=(--driver-info "redfish_password=${BMC_PASSWORD}")
      fi
      ;;
    idrac)
      [[ -n "$NODE_BMC_IP" ]] || fail "El nodo '${NODE_NAME}' usa driver 'idrac' pero bmc_ip está vacío."
      if [[ "$NODE_BMC_IP" == http://* || "$NODE_BMC_IP" == https://* ]]; then
        REDFISH_ADDRESS="$NODE_BMC_IP"
      else
        REDFISH_ADDRESS="https://${NODE_BMC_IP}"
      fi
      if [[ -z "$BMC_USERNAME" || -z "$BMC_PASSWORD" ]]; then
        fail "El nodo '${NODE_NAME}' usa driver 'idrac' y requiere BMC_USERNAME y BMC_PASSWORD en .env."
      fi
      CREATE_ARGS+=(
        --power-interface idrac-redfish
        --management-interface idrac-redfish
        --bios-interface idrac-redfish
      )
      DRIVER_INFO_ARGS+=(
        --driver-info "redfish_address=${REDFISH_ADDRESS}"
        --driver-info "redfish_verify_ca=${EFFECTIVE_VERIFY_CA}"
        --driver-info "redfish_username=${BMC_USERNAME}"
        --driver-info "redfish_password=${BMC_PASSWORD}"
      )
      if [[ -n "$NODE_BMC_SYSTEM_ID" ]]; then
        DRIVER_INFO_ARGS+=(--driver-info "redfish_system_id=${NODE_BMC_SYSTEM_ID}")
      fi
      ;;
    ipmi)
      [[ -n "$NODE_BMC_IP" ]] || fail "El nodo '${NODE_NAME}' usa driver 'ipmi' pero bmc_ip está vacío."
      if [[ -z "$BMC_USERNAME" || -z "$BMC_PASSWORD" ]]; then
        fail "El nodo '${NODE_NAME}' usa driver 'ipmi' y requiere BMC_USERNAME y BMC_PASSWORD en .env."
      fi
      CREATE_ARGS+=(
        --power-interface ipmitool
        --management-interface ipmitool
      )
      DRIVER_INFO_ARGS+=(
        --driver-info "ipmi_address=${NODE_BMC_IP}"
        --driver-info "ipmi_username=${BMC_USERNAME}"
        --driver-info "ipmi_password=${BMC_PASSWORD}"
      )
      ;;
    *)
      fail "Driver no soportado para '${NODE_NAME}': '${NODE_DRIVER}'."
      ;;
  esac

  echo "==> Enrolando/actualizando nodo '${NODE_NAME}' (driver: ${NODE_DRIVER}, MAC: ${NODE_MAC}, boot_mode: ${BOOT_MODE})..."
  EXISTING_PORT="$(kolla_system openstack baremetal port list --address "$NODE_MAC" -f value -c uuid)"
  if ! kolla_system openstack baremetal node show "$NODE_NAME" >/dev/null 2>&1; then
    [[ -z "$EXISTING_PORT" ]] || fail "MAC de otro nodo o error consultando el nodo"
    kolla_system openstack baremetal node create "${CREATE_ARGS[@]}" >/dev/null
  fi

  SET_ARGS=(
    --driver-info "deploy_kernel=${IPA_KERNEL_UUID}"
    --driver-info "deploy_ramdisk=${IPA_INITRAMFS_UUID}"
    "${DRIVER_INFO_ARGS[@]}"
    --property "cpus=${CPUS}"
    --property "memory_mb=${MEMORY_MB}"
    --property "local_gb=${LOCAL_GB}"
    --property "cpu_arch=x86_64"
    --property "capabilities=boot_mode:${BOOT_MODE}"
  )
  if [[ -n "$ROOT_DEVICE" ]]; then
    ROOT_DEV_JSON="$(python3 -c 'import json, sys; print(json.dumps(dict([sys.argv[1].split("=",1)]) if "=" in sys.argv[1] else {"name":sys.argv[1]}))' "$ROOT_DEVICE")"
    SET_ARGS+=(--property "root_device=${ROOT_DEV_JSON}")
  fi


  NODE_UUID="$(kolla_system openstack baremetal node show "$NODE_NAME" -f value -c uuid)"
  STATE="$(kolla_system openstack baremetal node show "$NODE_UUID" -f value -c provision_state)"
  case "$STATE" in
    enroll|manageable|available) ;;
    *) fail "Estado inesperado de $NODE_NAME: $STATE" ;;
  esac
  if [[ -z "$EXISTING_PORT" ]]; then
    [[ "$STATE" == enroll ]] || fail "Nodo registrado sin la MAC indicada"
    existing_addresses="$(kolla_system openstack baremetal port list --node "$NODE_UUID" -f value -c address)"
    [[ -z "$existing_addresses" ]] || fail "Nodo con otro puerto"
    kolla_system openstack baremetal port create "$NODE_MAC" --node "$NODE_UUID" >/dev/null
    echo "    Puerto creado: ${NODE_MAC} -> ${NODE_UUID}"
  else
    owner="$(kolla_system openstack baremetal port show "$EXISTING_PORT" -f value -c node_uuid)"
    [[ "$owner" == "$NODE_UUID" ]] || fail "La MAC pertenece a otro nodo"
    echo "    Puerto ya registrado: ${NODE_MAC} (${EXISTING_PORT})"
  fi

  case "$STATE" in
    enroll|manageable) kolla_system openstack baremetal node set "$NODE_UUID" "${SET_ARGS[@]}" ;;
    available) ;;
    *) fail "Estado no admitido: $STATE" ;;
  esac
  if [[ "$STATE" == "enroll" ]]; then
    echo "    Transición: enroll -> manageable -> available (sin automated clean)"
    kolla_system openstack baremetal node manage "$NODE_UUID" --wait 60
    kolla_system openstack baremetal node set "$NODE_UUID" --no-automated-clean 2>/dev/null || echo "    Aviso: --no-automated-clean omitido por RBAC; automated_clean=false ya rige en ironic.conf"
    kolla_system openstack baremetal node provide "$NODE_UUID" --wait 120
  elif [[ "$STATE" == "manageable" ]]; then
    echo "    Transición: manageable -> available (sin automated clean)"
    kolla_system openstack baremetal node set "$NODE_UUID" --no-automated-clean 2>/dev/null || echo "    Aviso: --no-automated-clean omitido por RBAC; automated_clean=false ya rige en ironic.conf"
    kolla_system openstack baremetal node provide "$NODE_UUID" --wait 120
  else
    echo "    Estado actual de '${NODE_NAME}': ${STATE} (sin cambios de transición)."
  fi
done <<< "$NODES_ROWS"

echo "==> Estado actual de nodos bare-metal en Kolla Ironic:"
kolla_system openstack baremetal node list
