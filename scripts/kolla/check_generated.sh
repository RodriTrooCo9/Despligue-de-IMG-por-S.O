#!/usr/bin/env bash
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
OUT="${1:-$REPO_ROOT/openstack/generated}"
exec python3 "$REPO_ROOT/scripts/kolla/sync_kolla_from_csv.py" --verify --output-dir "$OUT" \
  --target "${TARGET:-prod}" --profile "${KOLLA_PROFILE:-minimal}" --csv "${CSV:-$REPO_ROOT/inventory/nodes.csv}" --env-file "${KOLLA_ENV_FILE:-$REPO_ROOT/.env}"
