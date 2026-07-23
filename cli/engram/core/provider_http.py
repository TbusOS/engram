"""Shared security plumbing for HTTP provider clients.

One hardened implementation for every subsystem that POSTs to a
user-configured endpoint with an optional Bearer key (observer Tier-1
LLM providers, the relevance remote embedder/reranker). Extracted from
``engram/observer/providers/openai_compatible.py`` and
``engram/observer/config.py`` after their 2026-04-30 security review
(F1 env allowlist, F2 cross-host redirect stripping) so the relevance
remote backend reuses the reviewed behavior instead of drifting copies.

Callers wrap the neutral exceptions (:class:`ValueError` /
:class:`EnvRefError`) into their own taxonomies (``ProviderError``,
``ObserverConfigError``) at the boundary.
"""

from __future__ import annotations

import os
import urllib.parse
import urllib.request
from typing import Any

__all__ = [
    "ALLOWED_SCHEMES",
    "API_KEY_ENV_PREFIXES",
    "API_KEY_ENV_SUFFIXES",
    "EnvRefError",
    "NoCrossHostAuthRedirect",
    "resolve_env_ref",
    "safe_opener",
    "validate_http_endpoint",
]

ALLOWED_SCHEMES = frozenset({"http", "https"})


class NoCrossHostAuthRedirect(urllib.request.HTTPRedirectHandler):
    """Drop the Authorization header on redirects that change host.

    Security reviewer F2 — without this, a 302 to attacker.example
    receives our ``Bearer <api_key>``. Same-host redirects keep the
    header so legitimate API surface migrations still work.
    """

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        # Defense-in-depth: refuse redirects out of http(s) entirely —
        # urllib's default handler set would follow an ftp:// Location.
        if urllib.parse.urlparse(newurl).scheme not in ALLOWED_SCHEMES:
            return None
        new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new_req is None:
            return None
        old_host = urllib.parse.urlparse(req.full_url).netloc
        new_host = urllib.parse.urlparse(newurl).netloc
        if old_host != new_host:
            for header_name in ("Authorization", "Auth"):
                # urllib.Request stores headers case-insensitively under
                # ``unredirected_hdrs`` and ``headers``; clear both.
                new_req.unredirected_hdrs.pop(header_name, None)
                new_req.headers.pop(header_name, None)
        return new_req


def safe_opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(NoCrossHostAuthRedirect)


def validate_http_endpoint(endpoint: str, *, label: str) -> None:
    """Reject non-http(s) endpoints (``file://`` and friends) up-front."""
    parsed = urllib.parse.urlparse(endpoint)
    if parsed.scheme not in ALLOWED_SCHEMES or not parsed.netloc:
        raise ValueError(f"{label} endpoint must be http(s)://; got {endpoint!r}")


# Security reviewer F1 — restrict env-var expansion in api_key fields
# to a closed allowlist. Without this, ``api_key = "$HOME"`` silently
# sends the home dir as a Bearer token to whatever endpoint was
# configured. The allowlist accepts engram-managed names and the
# conventional ``*_API_KEY`` / ``*_TOKEN`` patterns.
API_KEY_ENV_PREFIXES: tuple[str, ...] = ("ENGRAM_",)
API_KEY_ENV_SUFFIXES: tuple[str, ...] = ("_API_KEY", "_TOKEN")


class EnvRefError(ValueError):
    """An api_key value or its ``$ENV`` reference violates the F1 rules."""


def _is_api_key_env_name(name: str) -> bool:
    if name.startswith(API_KEY_ENV_PREFIXES):
        return True
    return any(name.endswith(suffix) for suffix in API_KEY_ENV_SUFFIXES)


def resolve_env_ref(value: str | None, *, field: str = "api_key") -> str | None:
    """Expand ``$VAR`` / ``${VAR}`` env refs for an api-key field.

    Constraints (security reviewer F1, 2026-04-30):

    - Only env names matching :data:`API_KEY_ENV_PREFIXES` /
      :data:`API_KEY_ENV_SUFFIXES` are honoured. Anything else raises
      :class:`EnvRefError` so a client never silently sends ``$HOME``
      or ``$AWS_SECRET_ACCESS_KEY`` as Bearer auth.
    - An unset allowlisted env name is also an error — failing closed
      surfaces "your DEEPSEEK_API_KEY is unset" instead of degrading to
      anonymous calls.
    - Literal values containing path separators are rejected because
      legitimate API tokens never look like ``/Users/...``.
    """
    if value is None:
        return None
    s = value.strip()
    if not s:
        return None
    if not s.startswith("$"):
        # Literal token; refuse anything that looks like a filesystem path.
        if s.startswith(("/", "\\")) or "/" in s:
            raise EnvRefError(
                f"{field} looks like a filesystem path; refusing to send as Bearer"
            )
        return s

    name = s[2:-1] if s.startswith("${") and s.endswith("}") else s[1:]

    if not name:
        raise EnvRefError(f"{field} env reference is missing a variable name")
    if not _is_api_key_env_name(name):
        raise EnvRefError(
            f"env var {name!r} is not in the {field} allowlist "
            f"(prefixes {API_KEY_ENV_PREFIXES}, suffixes {API_KEY_ENV_SUFFIXES})"
        )
    val = os.environ.get(name)
    if val is None:
        raise EnvRefError(
            f"{field} references env var {name!r} but it is unset; "
            "set it before invoking the client"
        )
    val = val.strip()
    if not val:
        raise EnvRefError(f"env var {name!r} is empty")
    return val
