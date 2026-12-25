#!/usr/bin/env python3
"""PreToolUse hook guard to block writes to protected or out-of-scope repo areas."""

from __future__ import annotations

import fnmatch
import json
import os
import sys
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parent
AGENTS_DIR = SCRIPT_DIR.parent
REPO_ROOT = AGENTS_DIR.parent
AREAS_FILE = AGENTS_DIR / "areas.json"


def matches_any(rel_path: str, patterns: list[str]) -> bool:
    for pattern in patterns:
        if fnmatch.fnmatch(rel_path, pattern):
            return True
        if pattern.endswith("/*") and rel_path == pattern[:-2]:
            return True
    return False


def emit(decision: str, reason: str | None = None) -> None:
    payload: dict[str, str] = {"decision": decision}
    if reason:
        payload["reason"] = reason
    sys.stdout.write(json.dumps(payload, ensure_ascii=False))
    sys.stdout.flush()


def main() -> int:
    try:
        raw = sys.stdin.read()
        data = json.loads(raw) if raw.strip() else {}
    except Exception:
        emit("allow")
        return 0

    tool_call = data.get("toolCall") or {}
    tool_name = tool_call.get("name", "")
    args = tool_call.get("args") or {}

    if tool_name not in {"write_file", "edit_file"}:
        emit("allow")
        return 0

    target = args.get("Path")
    if not target or not isinstance(target, str):
        emit("allow")
        return 0

    try:
        repo_root = REPO_ROOT.resolve()
        target_path = Path(target).expanduser().resolve()
        rel_path = target_path.relative_to(repo_root).as_posix()
    except ValueError:
        # Outside this repository: do not block.
        emit("allow")
        return 0

    try:
        config = json.loads(AREAS_FILE.read_text(encoding="utf-8"))
    except Exception:
        emit("allow")
        return 0

    for rule in config.get("protected", []):
        patterns = rule.get("patterns", [])
        exceptions = rule.get("exceptions", [])
        if matches_any(rel_path, patterns) and not matches_any(rel_path, exceptions):
            category = rule.get("category", "protegida")
            reason = rule.get("reason", "Modificación bloqueada por política del proyecto.")
            emit("deny", f"Área protegida ({category}): '{rel_path}'. {reason}")
            return 0

    active_area = os.environ.get("AGY_AGENT_AREA", "").strip()
    if active_area:
        areas = config.get("areas", {})
        area_cfg = areas.get(active_area)
        if area_cfg is not None:
            allowed = area_cfg.get("allowed", [])
            if not matches_any(rel_path, allowed):
                emit(
                    "deny",
                    f"Agente '{active_area}' no tiene permiso para modificar '{rel_path}'. "
                    f"Solo puede editar su área asignada.",
                )
                return 0

    emit("allow")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
