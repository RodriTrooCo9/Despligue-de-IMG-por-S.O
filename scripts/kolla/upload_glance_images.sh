#!/usr/bin/env bash
# ==============================================================================
# Opción 3: Descarga en caché y carga idempotente de imágenes IPA y SO en Glance
# Lee el catálogo declarativo openstack/images.yml
# ==============================================================================
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
OPENRC="${REPO_ROOT}/openstack/secrets/admin-openrc.sh"
IMAGES_CATALOG="${REPO_ROOT}/openstack/images.yml"
NODES_JSON="${REPO_ROOT}/openstack/generated/nodes.json"
CACHE_DIR="${REPO_ROOT}/artifacts/kolla-cache"
DEFAULT_IMAGE="debian-13-amd64"
UPLOAD_ALL=false
REQUESTED_IMAGES=()

usage() {
  cat <<'EOF'
Uso: upload_glance_images.sh [opciones]

Opciones:
  --openrc <ruta>        Archivo admin-openrc.sh (default: openstack/secrets/admin-openrc.sh)
  --catalog <ruta>       Catálogo YAML de imágenes (default: openstack/images.yml)
  --nodes-json <ruta>    Manifiesto nodes.json para detectar imágenes requeridas (opcional)
  --cache-dir <ruta>     Directorio local de caché (default: artifacts/kolla-cache)
  --image <nombre>       Nombre lógico de imagen SO a subir (repetible)
  --all                  Sube todas las imágenes definidas en os_images del catálogo
  -h, --help             Muestra esta ayuda
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --openrc)
      OPENRC="$2"
      shift 2
      ;;
    --catalog)
      IMAGES_CATALOG="$2"
      shift 2
      ;;
    --nodes-json)
      NODES_JSON="$2"
      shift 2
      ;;
    --cache-dir)
      CACHE_DIR="$2"
      shift 2
      ;;
    --image)
      REQUESTED_IMAGES+=("$2")
      shift 2
      ;;
    --all)
      UPLOAD_ALL=true
      shift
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

command -v openstack >/dev/null 2>&1 || fail "No se encontró el CLI 'openstack' en PATH."
command -v curl >/dev/null 2>&1 || fail "No se encontró 'curl' en PATH."
command -v python3 >/dev/null 2>&1 || fail "No se encontró 'python3' en PATH."
[[ -f "$IMAGES_CATALOG" ]] || fail "No se encontró el catálogo de imágenes: ${IMAGES_CATALOG}"

mkdir -p "$CACHE_DIR"

echo "==> Resolviendo lista de imágenes desde ${IMAGES_CATALOG}..."
IMAGE_ENTRIES="$(
  python3 - "$IMAGES_CATALOG" "$NODES_JSON" "$DEFAULT_IMAGE" "$UPLOAD_ALL" "${REQUESTED_IMAGES[@]}" <<'PY'
import json
import os
import sys
import yaml

catalog_path = sys.argv[1]
nodes_json_path = sys.argv[2]
default_image = sys.argv[3]
upload_all = sys.argv[4].lower() == "true"
requested = list(sys.argv[5:])

with open(catalog_path, "r", encoding="utf-8") as fh:
    catalog = yaml.safe_load(fh) or {}

entries = []

import re

def add_entry(name, meta, default_disk, default_container):
    if not isinstance(meta, dict):
        return
    url = (meta.get("url") or "").strip()
    if not url:
        raise SystemExit(f"Imagen '{name}' sin URL en {catalog_path}")
    disk_fmt = (meta.get("disk_format") or default_disk).strip()
    cont_fmt = (meta.get("container_format") or default_container).strip()
    filename = (meta.get("filename") or os.path.basename(url.split("?", 1)[0]) or f"{name}.{disk_fmt}").strip()
    checksum = meta.get("checksum", "")
    if not re.fullmatch(r"sha256:[a-f0-9]{64}|sha512:[a-f0-9]{128}", checksum):
        raise SystemExit(f"Falta checksum aprobado para {name}")
    if not url.startswith("https://") or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", filename):
        raise SystemExit("URL o archivo inválido")
    entries.append((name, url, disk_fmt, cont_fmt, filename, checksum))

ipa_kernel = catalog.get("ipa_kernel")
if ipa_kernel:
    add_entry(ipa_kernel.get("name", "ipa-kernel"), ipa_kernel, "aki", "aki")

ipa_initramfs = catalog.get("ipa_initramfs")
if ipa_initramfs:
    add_entry(ipa_initramfs.get("name", "ipa-initramfs"), ipa_initramfs, "ari", "ari")

raw_os = catalog.get("os_images") or {}
os_map = {}
if isinstance(raw_os, dict):
    for key, val in raw_os.items():
        if isinstance(val, dict):
            os_map[val.get("name") or key] = val
            os_map[key] = val
elif isinstance(raw_os, list):
    for item in raw_os:
        if isinstance(item, dict) and item.get("name"):
            os_map[item["name"]] = item

target_os = set(requested)
if upload_all:
    target_os.update(
        (v.get("name") or k) for k, v in (raw_os.items() if isinstance(raw_os, dict) else [(i["name"], i) for i in raw_os if isinstance(i, dict) and i.get("name")])
    )
else:
    if not target_os and os.path.isfile(nodes_json_path):
        with open(nodes_json_path, "r", encoding="utf-8") as nfh:
            ndata = json.load(nfh)
        net_def = (ndata.get("network") or {}).get("default_image") or default_image
        for node in ndata.get("nodes") or []:
            target_os.add((node.get("image") or net_def).strip())
    if not target_os:
        target_os.add(default_image)

for img_name in sorted(target_os):
    if img_name not in os_map:
        raise SystemExit(f"Imagen SO '{img_name}' no encontrada en {catalog_path}")
    meta = os_map[img_name]
    add_entry(meta.get("name") or img_name, meta, "qcow2", "bare")

for name, url, disk_fmt, cont_fmt, filename, checksum in entries:
    print(f"{name}\t{url}\t{disk_fmt}\t{cont_fmt}\t{filename}\t{checksum}")
PY
)"

verify_glance() {
  [[ "$(openstack image show "$1" -f value -c status)" == active ]] || fail "Imagen inactiva"
  remote="$(openstack image save "$1" | "$SUM")"
  [[ "${remote%% *}" == "$DIGEST" ]] || fail "Imagen de Glance distinta de la aprobada"
}

while IFS=$'\t'  read -r IMG_NAME IMG_URL DISK_FMT CONT_FMT FILENAME CHECKSUM; do
  [[ -n "$IMG_NAME" ]] || continue

  SUM="${CHECKSUM%%:*}sum"
  DIGEST="${CHECKSUM#*:}"

  LOCAL_FILE="${CACHE_DIR}/${FILENAME}"
  if [[ ! -f "$LOCAL_FILE" ]]; then
    echo "==> Descargando '${IMG_NAME}' desde ${IMG_URL}..."
    TMP_FILE="$(mktemp "$CACHE_DIR/download.XXXXXXXX")"
    trap 'rm -f "$TMP_FILE"' EXIT
    curl -fSL --retry 3 --retry-delay 2 -o "$TMP_FILE" "$IMG_URL"
    echo "$DIGEST  $TMP_FILE" | "$SUM" -c -
    mv "$TMP_FILE" "$LOCAL_FILE"
  else
    echo "==> Usando caché local: ${LOCAL_FILE}"
  fi

  echo "$DIGEST  $LOCAL_FILE" | "$SUM" -c -
  if EXISTING_ID="$(openstack image show "$IMG_NAME" -f value -c id 2>/dev/null)"; then
    verify_glance "$EXISTING_ID"
    continue
  fi
  echo "==> Subiendo '${IMG_NAME}' a Glance (disk=${DISK_FMT}, container=${CONT_FMT})..."
  CREATED_ID="$(
    openstack image create "$IMG_NAME" \
      --file "$LOCAL_FILE" \
      --disk-format "$DISK_FMT" \
      --container-format "$CONT_FMT" \
      --public \
      -f value -c id
  )"
  verify_glance "$CREATED_ID"
  echo "==> [OK] Imagen '${IMG_NAME}' creada en Glance (UUID: ${CREATED_ID})."
done <<< "$IMAGE_ENTRIES"

echo "==> Imágenes disponibles en Glance:"
openstack image list
