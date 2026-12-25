#!/usr/bin/env bash
# ==============================================================================
# Opción 3: Despliegue de OpenStack Kolla-Ansible (Keystone + Glance + Ironic)
# Incluye guardas de preflight obligatorias para evitar colisiones con:
#   - Opción 1: Ironic Standalone (Podman) + dnsmasq + nginx
#   - Opción 2: Debian Netboot (debian-netboot-dhcp / debian-netboot-http)
# ==============================================================================
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
INVENTORY="${REPO_ROOT}/openstack/generated/multinode"
GLOBALS="${REPO_ROOT}/openstack/generated/globals.yml"
PASSWORDS="${REPO_ROOT}/openstack/secrets/passwords.yml"
CONFIGDIR="$REPO_ROOT/openstack/secrets/runtime"
CHECK_ONLY=false
SKIP_BOOTSTRAP=false

usage() {
  cat <<'EOF'
Uso: deploy_kolla.sh [opciones]

Opciones:
  --check-only           Ejecuta solo las validaciones y guardas de conflicto (sin kolla-ansible)
  --skip-bootstrap       Omite la fase bootstrap-servers de kolla-ansible
  --inventory <ruta>     Ruta al inventario multinode (default: openstack/generated/multinode)
  --globals <ruta>       Ruta a globals.yml generado (default: openstack/generated/globals.yml)
  --passwords <ruta>     Ruta a passwords.yml (default: openstack/secrets/passwords.yml)
  --configdir <ruta>     Directorio de configuración Kolla (default: openstack/secrets/runtime)
  -h, --help             Muestra esta ayuda
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --check-only)
      CHECK_ONLY=true
      shift
      ;;
    --skip-bootstrap)
      SKIP_BOOTSTRAP=true
      shift
      ;;
    --inventory)
      INVENTORY="$2"
      shift 2
      ;;
    --globals)
      GLOBALS="$2"
      shift 2
      ;;
    --passwords)
      PASSWORDS="$2"
      shift 2
      ;;
    --configdir)
      CONFIGDIR="$2"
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

echo "==> [Preflight 1/5] Verificando archivos generados y ausencia de placeholders..."
[[ -f "$INVENTORY" ]] || fail "No existe ${INVENTORY}. Ejecuta primero: make kolla-sync"
[[ -f "$GLOBALS" ]] || fail "No existe ${GLOBALS}. Ejecuta primero: make kolla-sync"

OUT=$(dirname "$(realpath "$INVENTORY")")
[[ "$(realpath "$GLOBALS")" == "$OUT/globals.yml" && "$(realpath "$INVENTORY")" == "$OUT/multinode" ]] || fail "Usa el mismo directorio generado para ambos archivos"
"${REPO_ROOT}/scripts/kolla/check_generated.sh" "$OUT"

if grep -q OFFLINE_PREVIEW "$INVENTORY"; then
  fail "Regenera con make kolla-sync en el entorno virtual de Kolla."
fi
ansible-inventory -i "$INVENTORY" --list | python3 -c '
import json, sys
inv=json.load(sys.stdin)
def hosts(group):
    data=inv[group]
    return set(data.get("hosts", [])).union(*(hosts(g) for g in data.get("children", [])))
control=hosts("control")
if len(control)!=1 or any(hosts(g)!=control for g in ("keystone","glance-api","ironic-api","ironic-conductor","mariadb","rabbitmq")):
    sys.exit("Grupos de Kolla incoherentes")
'
if grep -Eq '<[A-Za-z0-9_.-]+>' "$INVENTORY"; then
  fail "El inventario ${INVENTORY} todavía contiene placeholders (<...>). Regenera con: make kolla-sync"
fi
if grep -Eq '<[A-Za-z0-9_.-]+>' "$GLOBALS"; then
  fail "El archivo ${GLOBALS} todavía contiene placeholders (<...>). Regenera con: make kolla-sync"
fi

echo "==> [Preflight 2/5] Verificando openstack/secrets/passwords.yml..."
[[ -f "$PASSWORDS" ]] || fail "No existe ${PASSWORDS}. Cópialo desde openstack/secrets/passwords.yml.example y ejecuta kolla-genpwd."
if grep -q 'CHANGEME_' "$PASSWORDS"; then
  fail "${PASSWORDS} todavía contiene valores CHANGEME_. Genera contraseñas reales (p. ej. kolla-genpwd -p ${PASSWORDS})."
fi

echo "==> [Preflight 3/5] Verificando binario kolla-ansible..."
if ! command -v kolla-ansible >/dev/null 2>&1; then
  fail "No se encontró 'kolla-ansible' en PATH. Instala kolla-ansible en tu entorno virtual antes de continuar."
fi

echo "==> [Preflight 4/5] Resolviendo controlador destino desde ${INVENTORY}..."
read -r CTRL_HOST CTRL_USER CTRL_KEY CTRL_PORT < <(
  python3 - "$INVENTORY" <<'PY'
import shlex
import sys

inv_path = sys.argv[1]
in_control = False
host = user = key = port = ""

with open(inv_path, "r", encoding="utf-8") as fh:
    for raw in fh:
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith(";"):
            continue
        if line.startswith("[") and line.endswith("]"):
            in_control = (line == "[control]")
            continue
        if in_control:
            tokens = shlex.split(line)
            if not tokens:
                continue
            host = tokens[0]
            for tok in tokens[1:]:
                if "=" in tok:
                    k, v = tok.split("=", 1)
                    if k == "ansible_host":
                        host = v
                    elif k == "ansible_user":
                        user = v
                    elif k == "ansible_ssh_private_key_file":
                        key = v
                    elif k == "ansible_port":
                        port = v
            break

if not host:
    sys.exit("No se encontró ningún host en la sección [control] del inventario.")
print(host, user or "-", key or "-", port or "22")
PY
)

SSH_OPTS=(
  -o BatchMode=yes
  -o StrictHostKeyChecking=yes
  -o ConnectTimeout=10
  -p "$CTRL_PORT"
)
if [[ "$CTRL_KEY" != "-" ]]; then
  EXPANDED_KEY="${CTRL_KEY/#\~/$HOME}"
  if [[ -f "$EXPANDED_KEY" ]]; then
    SSH_OPTS+=(-i "$EXPANDED_KEY")
  fi
fi
SSH_TARGET="$CTRL_HOST"
if [[ "$CTRL_USER" != "-" ]]; then
  SSH_TARGET="${CTRL_USER}@${CTRL_HOST}"
fi

echo "==> [Preflight 5/5] Auditando conflictos de servicios, Podman y puertos en ${SSH_TARGET}..."
ssh "${SSH_OPTS[@]}" "$SSH_TARGET" 'bash -s' <<'REMOTE_GUARD'
set -euo pipefail

CONFLICT_UNITS=(
  dnsmasq.service
  nginx.service
  ironic-conductor.service
  debian-netboot-dhcp.service
  debian-netboot-http.service
)

ACTIVE_UNITS=()
for unit in "${CONFLICT_UNITS[@]}"; do
  state="$(systemctl is-active "$unit" 2>/dev/null || true)"
  if [[ "$state" == "active" || "$state" == "activating" ]]; then
    ACTIVE_UNITS+=("$unit")
  fi
done

if [[ ${#ACTIVE_UNITS[@]} -gt 0 ]]; then
  echo "ERROR: Servicios de Opción 1 o Opción 2 activos en el controlador: ${ACTIVE_UNITS[*]}" >&2
  echo "Detén y deshabilita estos servicios antes de desplegar Kolla:" >&2
  echo "  sudo systemctl disable --now ${ACTIVE_UNITS[*]}" >&2
  exit 1
fi

if command -v podman >/dev/null 2>&1; then
  PODMAN_IRONIC="$(podman ps -q --filter name=ironic-conductor 2>/dev/null || true)"
  if [[ -n "$PODMAN_IRONIC" ]]; then
    echo "ERROR: El contenedor Podman 'ironic-conductor' sigue en ejecución (${PODMAN_IRONIC})." >&2
    echo "Deténlo antes de desplegar Kolla:" >&2
    echo "  sudo systemctl disable --now ironic-conductor.service && sudo podman rm -f ironic-conductor" >&2
    exit 1
  fi
fi

KOLLA_RUNNING=""
if command -v docker >/dev/null 2>&1; then
  KOLLA_RUNNING="$(docker ps -q --filter name=ironic_conductor 2>/dev/null || true)"
fi

if [[ -z "$KOLLA_RUNNING" ]]; then
  UDP_CONFLICTS="$(ss -H -uln '( sport = :67 or sport = :69 )' 2>/dev/null || true)"
  TCP_CONFLICTS="$(ss -H -tln '( sport = :5000 or sport = :6385 or sport = :8089 or sport = :9292 )' 2>/dev/null || true)"
  if [[ -n "$UDP_CONFLICTS" || -n "$TCP_CONFLICTS" ]]; then
    echo "ERROR: Se detectaron puertos en conflicto ya ocupados en el controlador (antes de iniciar Kolla):" >&2
    if [[ -n "$UDP_CONFLICTS" ]]; then
      echo "--- UDP (67, 69) ---" >&2
      echo "$UDP_CONFLICTS" >&2
    fi
    if [[ -n "$TCP_CONFLICTS" ]]; then
      echo "--- TCP (5000, 6385, 8089, 9292) ---" >&2
      echo "$TCP_CONFLICTS" >&2
    fi
    echo "Libera estos puertos (o detén Opción 1/2 con sudo systemctl disable --now dnsmasq.service nginx.service ironic-conductor.service debian-netboot-dhcp.service debian-netboot-http.service) y reintenta." >&2
    exit 1
  fi
fi

echo "OK: Controlador libre de conflictos para OpenStack Kolla."
REMOTE_GUARD

if [[ "$CHECK_ONLY" == "true" ]]; then
  echo "==> Modo --check-only finalizado correctamente."
  exit 0
fi

umask 077
[[ "$CONFIGDIR" != / && "$CONFIGDIR" != /etc && "$CONFIGDIR" != /etc/kolla ]] || fail "Usa un directorio privado para este despliegue"
mkdir -p "$CONFIGDIR"
[[ -O "$CONFIGDIR" && ! -L "$CONFIGDIR" && "$(stat -c %a "$CONFIGDIR")" == 700 ]] || fail "Se requiere un directorio propio con modo 0700"
install -m 0600 "$GLOBALS" "$CONFIGDIR/globals.yml"
install -m 0600 "$PASSWORDS" "$CONFIGDIR/passwords.yml"
KOLLA_ARGS=(-i "$INVENTORY" --configdir "$CONFIGDIR")

if [[ "$SKIP_BOOTSTRAP" != "true" ]]; then
  echo "==> [Kolla 1/4] Ejecutando bootstrap-servers..."
  kolla-ansible bootstrap-servers "${KOLLA_ARGS[@]}"
else
  echo "==> [Kolla 1/4] Omitiendo bootstrap-servers (--skip-bootstrap)."
fi

echo "==> [Kolla 2/4] Ejecutando prechecks..."
kolla-ansible prechecks "${KOLLA_ARGS[@]}"

echo "==> [Kolla 3/4] Ejecutando deploy..."
kolla-ansible deploy "${KOLLA_ARGS[@]}"

echo "==> [Kolla 4/4] Ejecutando post-deploy..."
kolla-ansible post-deploy "${KOLLA_ARGS[@]}"

echo "==> Despliegue de OpenStack Kolla completado."
