#!/usr/bin/env bash
# ==============================================================================
# Prepara llave SSH local y la distribuye al controlador PXE/Ironic
# Uso: ./scripts/bootstrap/setup_keys.sh <USUARIO>@<IP_CONTROLADOR>
# ==============================================================================

set -Eeuo pipefail

TARGET="${1:-}"
SSH_KEY="${SSH_KEY:-$HOME/.ssh/id_ed25519}"

if [[ ! -f "${SSH_KEY}" ]]; then
    echo "==> Generando par de llaves SSH en ${SSH_KEY}..."
    ssh-keygen -t ed25519 -N "" -f "${SSH_KEY}"
fi

if [[ -n "${TARGET}" ]]; then
    echo "==> Copiando llave pública a ${TARGET}..."
    ssh-copy-id -i "${SSH_KEY}.pub" "${TARGET}"
    echo "[OK] Llave distribuida en ${TARGET}."
else
    echo "Llave lista en ${SSH_KEY}. Para copiarla al controlador ejecuta:"
    echo "  $0 debian@<IP_CONTROLADOR>"
fi
