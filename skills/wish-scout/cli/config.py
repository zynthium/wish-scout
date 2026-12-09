"""Sidecar decision-model configuration storage, endpoint validation, and env resolution."""
from __future__ import annotations

import ipaddress
import json
import os
import tempfile
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any

VALID_PROTOCOLS = ("typesafe", "openai", "anthropic", "custom")
DEFAULT_TYPESAFE_API_BASE = "https://api.typesafe.ai/v1"
DEFAULT_TYPESAFE_MODEL = "jev-latest"
DEFAULT_SIDECAR_TIMEOUT = 15.0


@dataclass
class SidecarConfig:
    protocol: str = ""
    api_base: str = ""
    api_key: str = ""
    model: str = ""
    timeout: float = DEFAULT_SIDECAR_TIMEOUT
    source: str = "unconfigured"
    config_path: str = ""


def is_loopback_host(host: str) -> bool:
    h = (host or "").strip().lower()
    if h == "localhost" or h.endswith(".localhost"):
        return True
    h = h.strip("[]")
    try:
        return ipaddress.ip_address(h).is_loopback
    except ValueError:
        return False


def validate_api_base(api_base: str) -> str:
    """Validate http(s) URL, reject embedded credentials, and block plaintext non-loopback HTTP."""
    base = (api_base or "").strip()
    parts = urllib.parse.urlsplit(base)
    scheme = (parts.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise ValueError(f"Invalid api_base '{api_base}'. Must use http:// or https://.")
    if not parts.hostname:
        raise ValueError(f"Invalid api_base '{api_base}'. Missing hostname.")
    if parts.username or parts.password:
        raise ValueError("Invalid api_base. Embedded credentials in URL are not allowed.")
    try:
        _ = parts.port
    except ValueError as exc:
        raise ValueError(f"Invalid api_base port in '{api_base}'.") from exc
    if scheme == "http" and not is_loopback_host(parts.hostname):
        raise ValueError(
            f"Refusing plaintext HTTP to non-loopback host '{parts.hostname}' (HTTPS required)."
        )
    return base


def is_typesafe_url(url: str) -> bool:
    lowered = (url or "").strip().lower()
    return (
        "api.typesafe.ai" in lowered
        or "openrouter.ai/api/alpha/decisions" in lowered
        or lowered.rstrip("/").endswith("/systemone")
    )


def get_sidecar_config_path(config_path: str | Path | None = None) -> Path:
    if config_path is not None:
        return Path(config_path).expanduser()
    env_path = os.environ.get("SCOUT_SIDECAR_CONFIG", "").strip()
    if env_path:
        return Path(env_path).expanduser()
    xdg_cfg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg_cfg).expanduser() if xdg_cfg else (Path.home() / ".config")
    return base / "wish-scout" / "sidecar.json"


def validate_sidecar_fields(
    protocol: str,
    api_base: str = "",
    model: str = "",
    timeout: float = DEFAULT_SIDECAR_TIMEOUT,
) -> tuple[str, str, str, float]:
    proto = (protocol or "").strip().lower()
    if proto not in VALID_PROTOCOLS:
        raise ValueError(f"Unsupported protocol '{protocol}'. Expected one of: {', '.join(VALID_PROTOCOLS)}")
    base = (api_base or "").strip()
    mdl = (model or "").strip()
    if proto == "typesafe":
        if not base:
            base = DEFAULT_TYPESAFE_API_BASE
        if not mdl:
            mdl = DEFAULT_TYPESAFE_MODEL
    base = validate_api_base(base)
    if proto in ("openai", "anthropic") and not mdl:
        raise ValueError(f"--model is required when protocol is '{proto}'.")
    t_val = float(timeout)
    if t_val <= 0:
        raise ValueError("timeout must be greater than 0.")
    return proto, base, mdl, t_val


def load_sidecar_config(config_path: str | Path | None = None) -> SidecarConfig:
    path = get_sidecar_config_path(config_path)
    file_data: dict[str, Any] = {}
    has_file = False
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                file_data = loaded
                has_file = True
        except Exception:
            file_data = {}

    env_protocol = os.environ.get("SCOUT_DECISION_PROTOCOL", "").strip().lower()
    env_api_base = (
        os.environ.get("SCOUT_DECISION_API_BASE", "").strip()
        or os.environ.get("SCOUT_DECISION_API_URL", "").strip()
    )
    env_scout_key = os.environ.get("SCOUT_DECISION_API_KEY", "").strip()
    env_typesafe_key = os.environ.get("TYPESAFE_API_KEY", "").strip()
    env_model = os.environ.get("SCOUT_DECISION_MODEL", "").strip()
    env_timeout = os.environ.get("SCOUT_DECISION_TIMEOUT", "").strip()

    file_proto = str(file_data.get("protocol") or "").strip().lower()
    file_base = str(file_data.get("api_base") or "").strip()

    protocol = env_protocol or file_proto
    api_base = env_api_base or file_base
    model = env_model or str(file_data.get("model") or "").strip()

    apply_typesafe_key = bool(
        not env_scout_key
        and env_typesafe_key
        and (protocol in ("", "typesafe") or is_typesafe_url(api_base))
    )
    if env_scout_key:
        api_key = env_scout_key
    elif apply_typesafe_key:
        api_key = env_typesafe_key
    else:
        api_key = str(file_data.get("api_key") or "").strip()

    env_used = any([env_protocol, env_api_base, env_scout_key, apply_typesafe_key, env_model, env_timeout])

    timeout = DEFAULT_SIDECAR_TIMEOUT
    if env_timeout:
        try:
            timeout = float(env_timeout)
        except ValueError:
            timeout = DEFAULT_SIDECAR_TIMEOUT
    elif file_data.get("timeout") is not None:
        try:
            timeout = float(file_data["timeout"])
        except (TypeError, ValueError):
            timeout = DEFAULT_SIDECAR_TIMEOUT

    if protocol == "typesafe":
        if not api_base:
            api_base = DEFAULT_TYPESAFE_API_BASE
        if not model:
            model = DEFAULT_TYPESAFE_MODEL
    elif not protocol:
        if api_base and is_typesafe_url(api_base):
            protocol = "typesafe"
            if not model:
                model = DEFAULT_TYPESAFE_MODEL
        elif apply_typesafe_key:
            protocol = "typesafe"
            if not api_base:
                api_base = DEFAULT_TYPESAFE_API_BASE
            if not model:
                model = DEFAULT_TYPESAFE_MODEL
        elif api_base:
            protocol = "custom"

    if not api_base:
        source = "unconfigured"
    elif has_file and env_used:
        source = "file+env"
    elif env_used:
        source = "env"
    else:
        source = "file"

    return SidecarConfig(
        protocol=protocol,
        api_base=api_base,
        api_key=api_key,
        model=model,
        timeout=timeout,
        source=source,
        config_path=str(path),
    )


def save_sidecar_config(
    protocol: str,
    api_base: str = "",
    api_key: str = "",
    model: str = "",
    timeout: float = DEFAULT_SIDECAR_TIMEOUT,
    config_path: str | Path | None = None,
) -> Path:
    proto, base, mdl, t_val = validate_sidecar_fields(protocol, api_base, model=model, timeout=timeout)
    path = get_sidecar_config_path(config_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "protocol": proto,
        "api_base": base,
        "model": mdl,
        "api_key": (api_key or "").strip(),
        "timeout": t_val,
    }
    serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".sidecar.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(serialized)
        if os.name == "posix":
            os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, path)
        if os.name == "posix":
            os.chmod(path, 0o600)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return path


def clear_sidecar_config(config_path: str | Path | None = None) -> bool:
    path = get_sidecar_config_path(config_path)
    if path.exists():
        path.unlink()
        return True
    return False


def get_sidecar_status(cfg: SidecarConfig | None = None) -> dict[str, Any]:
    active = cfg if cfg is not None else load_sidecar_config()
    host = urllib.parse.urlsplit(active.api_base).hostname or ""
    typesafe_ready = bool(active.api_key) or is_loopback_host(host)
    configured = bool(
        active.api_base
        and active.protocol in VALID_PROTOCOLS
        and (
            active.protocol == "custom"
            or (active.protocol == "typesafe" and typesafe_ready)
            or (active.protocol in ("openai", "anthropic") and bool(active.model))
        )
    )
    return {
        "configured": configured,
        "protocol": active.protocol,
        "api_base": active.api_base,
        "model": active.model,
        "timeout": active.timeout,
        "api_key_present": bool(active.api_key),
        "source": active.source,
        "config_path": active.config_path,
    }


def get_preferences_path(prefs_path: str | Path | None = None) -> Path:
    if prefs_path is not None:
        return Path(prefs_path).expanduser()
    env_path = os.environ.get("SCOUT_PREFS_CONFIG", "").strip()
    if env_path:
        return Path(env_path).expanduser()
    xdg_cfg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg_cfg).expanduser() if xdg_cfg else (Path.home() / ".config")
    return base / "wish-scout" / "preferences.json"


def load_channel_preferences(prefs_path: str | Path | None = None) -> dict[str, Any]:
    path = get_preferences_path(prefs_path)
    default = {"disabled_channels": [], "skip_sidecar_prompt": False, "config_path": str(path)}
    if not path.is_file():
        return default
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default
    if not isinstance(loaded, dict):
        return default
    raw_disabled = loaded.get("disabled_channels") or []
    disabled = sorted({str(c).strip() for c in raw_disabled if str(c).strip()})
    return {
        "disabled_channels": disabled,
        "skip_sidecar_prompt": bool(loaded.get("skip_sidecar_prompt", False)),
        "config_path": str(path),
    }


def save_channel_preferences(
    disabled_channels: list[str] | None = None,
    skip_sidecar_prompt: bool | None = None,
    prefs_path: str | Path | None = None,
) -> Path:
    current = load_channel_preferences(prefs_path)
    path = get_preferences_path(prefs_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    merged_disabled = (
        sorted({str(c).strip() for c in disabled_channels if str(c).strip()})
        if disabled_channels is not None
        else current["disabled_channels"]
    )
    merged_skip = current["skip_sidecar_prompt"] if skip_sidecar_prompt is None else bool(skip_sidecar_prompt)
    payload = {
        "disabled_channels": merged_disabled,
        "skip_sidecar_prompt": merged_skip,
    }
    serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".prefs.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(serialized)
        if os.name == "posix":
            os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, path)
        if os.name == "posix":
            os.chmod(path, 0o600)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return path


def clear_channel_preferences(prefs_path: str | Path | None = None) -> bool:
    path = get_preferences_path(prefs_path)
    if path.exists():
        path.unlink()
        return True
    return False
