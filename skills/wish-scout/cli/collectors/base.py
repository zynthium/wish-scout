"""Shared HTTP helper, host-scoped auth, and 6-state status mapping."""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from cli.schemas import ChannelStatus

DEFAULT_USER_AGENT = "wish-scout/1.1 (+https://github.com/zynthium/wish-scout)"
MAX_HTTP_RESPONSE_BYTES = 10 * 1024 * 1024


class _UnsafeCollectorRedirectError(RuntimeError):
    """Raised when a collector redirect downgrades HTTPS or targets a non-HTTP(S) scheme."""


def _origin(parts: urllib.parse.SplitResult) -> tuple[str, str, int | None]:
    scheme = (parts.scheme or "").lower()
    host = (parts.hostname or "").lower()
    try:
        port = parts.port
    except ValueError:
        port = None
    if port is None:
        port = 443 if scheme == "https" else 80 if scheme == "http" else None
    return scheme, host, port


class _NoCrossHostAuthRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Strip auth/cookie headers cross-origin and refuse HTTPS->HTTP downgrade or non-HTTP(S) redirects."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new_req is None:
            return None
        old_parsed = urllib.parse.urlsplit(req.full_url)
        new_parsed = urllib.parse.urlsplit(new_req.full_url)
        old_scheme = (old_parsed.scheme or "").lower()
        new_scheme = (new_parsed.scheme or "").lower()
        if new_scheme not in ("http", "https"):
            raise _UnsafeCollectorRedirectError(f"Refusing redirect to non-HTTP(S) scheme: {new_scheme}")
        if old_scheme == "https" and new_scheme != "https":
            raise _UnsafeCollectorRedirectError("Refusing HTTPS->HTTP downgrade redirect")
        if _origin(old_parsed) != _origin(new_parsed):
            new_req.remove_header("Authorization")
            new_req.remove_header("Cookie")
            new_req.remove_header("X-api-key")
        return new_req

    def http_error_308(self, req, fp, code, msg, headers):
        return self.http_error_301(req, fp, code, msg, headers)


_OPENER = urllib.request.build_opener(_NoCrossHostAuthRedirectHandler())


def scoped_headers(
    url: str,
    extra_headers: dict[str, str] | None = None,
    github_token: str | None = None,
    context7_key: str | None = None,
) -> dict[str, str]:
    """Attach credentials strictly scoped to their owning host & scheme."""
    headers: dict[str, str] = {
        "User-Agent": DEFAULT_USER_AGENT,
        "Accept": "application/json",
    }
    if extra_headers:
        for key, val in extra_headers.items():
            if key.lower() == "authorization":
                continue
            headers[key] = val

    parsed = urllib.parse.urlparse(url)
    host = parsed.netloc.lower()
    if parsed.scheme == "https" and host == "api.github.com" and github_token:
        headers["Authorization"] = f"Bearer {github_token}"
    elif (
        parsed.scheme == "https"
        and host == "context7.com"
        and parsed.path.startswith("/api/")
        and context7_key
    ):
        headers["Authorization"] = f"Bearer {context7_key}"
    elif extra_headers:
        # Preserve caller-supplied Authorization only for non-GitHub/Context7 URLs if explicitly passed
        for key, val in extra_headers.items():
            if key.lower() == "authorization":
                headers[key] = val
    return headers


def _looks_like_html(content_type: str, body: str) -> bool:
    ctype = (content_type or "").lower()
    if "text/html" in ctype or "application/xhtml" in ctype:
        return True
    prefix = body.lstrip()[:64].lower()
    return prefix.startswith("<!doctype") or prefix.startswith("<html")


def _do_http_request(
    method: str,
    url: str,
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 8.0,
    not_found_as_zero: bool = False,
    expect_json: bool = True,
) -> tuple[Any, ChannelStatus, int | None, str]:
    req_headers: dict[str, str] = {
        "User-Agent": DEFAULT_USER_AGENT,
        "Accept": "application/json" if expect_json else "*/*",
    }
    if headers:
        req_headers.update(headers)

    data_bytes: bytes | None = None
    if payload is not None:
        req_headers.setdefault("Content-Type", "application/json")
        data_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    req = urllib.request.Request(url, data=data_bytes, headers=req_headers, method=method)
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            status_code = getattr(resp, "status", None) or resp.getcode()
            ctype = resp.headers.get("Content-Type", "") if resp.headers else ""
            raw_bytes = resp.read(MAX_HTTP_RESPONSE_BYTES + 1)
            if len(raw_bytes) > MAX_HTTP_RESPONSE_BYTES:
                return None, ChannelStatus.UNAVAILABLE, status_code, f"Response exceeded max size ({MAX_HTTP_RESPONSE_BYTES} bytes)"
            raw_text = raw_bytes.decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        code = int(exc.code)
        reason = exc.reason
        rem = exc.headers.get("X-RateLimit-Remaining", "") if exc.headers else ""
        try:
            exc.close()
        except Exception:
            pass
        if code == 401:
            return None, ChannelStatus.UNAUTHORIZED, code, f"HTTP 401: {reason}"
        if code == 404:
            if not_found_as_zero:
                return None, ChannelStatus.CONFIRMED_ZERO, code, f"HTTP 404: {reason}"
            return None, ChannelStatus.UNAVAILABLE, code, f"HTTP 404: {reason}"
        if code in (403, 429):
            rem_note = f" remaining={rem}" if rem else ""
            return None, ChannelStatus.UNAVAILABLE, code, f"HTTP {code} rate-limited/blocked{rem_note}: {reason}"
        return None, ChannelStatus.UNAVAILABLE, code, f"HTTP {code}: {reason}"
    except Exception as exc:
        return None, ChannelStatus.UNAVAILABLE, None, f"Network error: {exc}"

    if not expect_json:
        return raw_text, ChannelStatus.FOUND, status_code, ""

    if _looks_like_html(ctype, raw_text):
        return None, ChannelStatus.UNAVAILABLE, status_code, "HTML challenge/non-JSON response"

    try:
        parsed = json.loads(raw_text)
    except Exception as exc:
        return None, ChannelStatus.UNAVAILABLE, status_code, f"JSON parse error: {exc}"

    if not isinstance(parsed, (dict, list)):
        return None, ChannelStatus.UNAVAILABLE, status_code, "JSON root must be object or array"

    return parsed, ChannelStatus.FOUND, status_code, ""


def http_get_text(
    url: str,
    headers: dict[str, str] | None = None,
    timeout: float = 8.0,
    not_found_as_zero: bool = False,
) -> tuple[str | None, ChannelStatus, int | None, str]:
    return _do_http_request(
        "GET",
        url,
        headers=headers,
        timeout=timeout,
        not_found_as_zero=not_found_as_zero,
        expect_json=False,
    )


def http_get_json(
    url: str,
    headers: dict[str, str] | None = None,
    timeout: float = 8.0,
    not_found_as_zero: bool = False,
) -> tuple[Any, ChannelStatus, int | None, str]:
    return _do_http_request(
        "GET",
        url,
        headers=headers,
        timeout=timeout,
        not_found_as_zero=not_found_as_zero,
        expect_json=True,
    )


def http_post_json(
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str] | None = None,
    timeout: float = 8.0,
    not_found_as_zero: bool = False,
) -> tuple[Any, ChannelStatus, int | None, str]:
    return _do_http_request(
        "POST",
        url,
        payload=payload,
        headers=headers,
        timeout=timeout,
        not_found_as_zero=not_found_as_zero,
        expect_json=True,
    )


def http_put_json(
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str] | None = None,
    timeout: float = 8.0,
    not_found_as_zero: bool = False,
) -> tuple[Any, ChannelStatus, int | None, str]:
    return _do_http_request(
        "PUT",
        url,
        payload=payload,
        headers=headers,
        timeout=timeout,
        not_found_as_zero=not_found_as_zero,
        expect_json=True,
    )
