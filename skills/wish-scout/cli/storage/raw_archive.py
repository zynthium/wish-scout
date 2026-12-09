"""Raw response archiving in temp/configured directory (never pollutes CWD)."""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any


def _safe_segment(value: str, default: str = "item") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", (value or "").strip()).strip("._-")
    return cleaned or default


def get_raw_base_dir() -> Path:
    env_dir = os.environ.get("SCOUT_RAW_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser()
    return Path(tempfile.gettempdir()) / "wish-scout" / "raw"


def get_raw_dir(run_id: str) -> Path:
    target = get_raw_base_dir() / _safe_segment(run_id, "run")
    target.mkdir(parents=True, exist_ok=True)
    return target


def archive_json(run_id: str, name: str, payload: Any) -> tuple[str, str]:
    out_path = get_raw_dir(run_id) / f"{_safe_segment(name, 'artifact')}.json"
    serialized = json.dumps(payload, ensure_ascii=False, indent=2)
    out_path.write_text(serialized, encoding="utf-8")
    digest = hashlib.sha256(serialized.encode("utf-8")).hexdigest()
    return str(out_path), digest
