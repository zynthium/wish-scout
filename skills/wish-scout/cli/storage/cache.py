"""Atomic local JSON snapshot cache in user cache or temp directory."""
from __future__ import annotations

import json
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any


def _safe_name(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", (name or "").strip()).strip("._-")
    return cleaned or "cache_entry"


def get_cache_dir() -> Path:
    env_dir = os.environ.get("SCOUT_CACHE_DIR", "").strip()
    candidates = []
    if env_dir:
        candidates.append(Path(env_dir).expanduser())
    else:
        xdg_cache = os.environ.get("XDG_CACHE_HOME", "").strip()
        base = Path(xdg_cache).expanduser() if xdg_cache else (Path.home() / ".cache")
        candidates.append(base / "wish-scout" / "cache")
    user_scope = f"wish-scout-{os.getuid()}" if hasattr(os, "getuid") else "wish-scout"
    candidates.append(Path(tempfile.gettempdir()) / user_scope / "cache")

    for path in candidates:
        try:
            if path.is_symlink():
                continue
            path.mkdir(parents=True, exist_ok=True, mode=0o700)
            if os.name == "posix":
                os.chmod(path, 0o700)
            return path
        except OSError:
            continue
    return Path(tempfile.gettempdir())


def load_cached_json(name: str, max_age_seconds: int = 86400) -> Any:
    file_path = get_cache_dir() / f"{_safe_name(name)}.json"
    if not file_path.exists():
        return None
    try:
        if (time.time() - file_path.stat().st_mtime) > max_age_seconds:
            return None
        return json.loads(file_path.read_text(encoding="utf-8"))
    except Exception:
        return None


def save_cached_json(name: str, data: Any) -> str:
    cache_dir = get_cache_dir()
    file_path = cache_dir / f"{_safe_name(name)}.json"
    if file_path.is_symlink():
        raise OSError(f"Refusing to overwrite symlinked cache file: {file_path}")
    serialized = json.dumps(data, ensure_ascii=False)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{_safe_name(name)}.", suffix=".tmp", dir=str(cache_dir))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(serialized)
        if os.name == "posix":
            os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, file_path)
        if os.name == "posix":
            os.chmod(file_path, 0o600)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return str(file_path)
