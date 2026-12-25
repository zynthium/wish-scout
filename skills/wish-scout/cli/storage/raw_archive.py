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
    user_scope = f"wish-scout-{os.getuid()}" if hasattr(os, "getuid") else "wish-scout"
    return Path(tempfile.gettempdir()) / user_scope / "raw"


def _ensure_private_dir(path: Path) -> None:
    if path.is_symlink():
        raise OSError(f"Refusing to use symlinked archive directory: {path}")
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name == "posix":
        try:
            st = path.lstat()
            if hasattr(os, "getuid") and st.st_uid != os.getuid():
                raise OSError(f"Archive directory not owned by current user: {path}")
            os.chmod(path, 0o700)
        except OSError:
            raise


def get_raw_dir(run_id: str) -> Path:
    base = get_raw_base_dir()
    if not os.environ.get("SCOUT_RAW_DIR", "").strip():
        _ensure_private_dir(base.parent)
    _ensure_private_dir(base)
    target = base / _safe_segment(run_id, "run")
    _ensure_private_dir(target)
    return target


def archive_json(run_id: str, name: str, payload: Any) -> tuple[str, str]:
    raw_dir = get_raw_dir(run_id)
    safe_name = _safe_segment(name, "artifact")
    out_path = raw_dir / f"{safe_name}.json"
    if out_path.is_symlink():
        raise OSError(f"Refusing to overwrite symlinked archive file: {out_path}")
    serialized = json.dumps(payload, ensure_ascii=False, indent=2)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{safe_name}.", suffix=".tmp", dir=str(raw_dir))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(serialized)
        if os.name == "posix":
            os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, out_path)
        if os.name == "posix":
            os.chmod(out_path, 0o600)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    digest = hashlib.sha256(serialized.encode("utf-8")).hexdigest()
    return str(out_path), digest
