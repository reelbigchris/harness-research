"""Lazy, cached host accessors.

`win()` / `centos()` build a host from env on first use and cache it. Lazy so a
session that only touches Windows never needs CentOS creds (and vice versa).
Both the MCP server and the auto-recorded scripts use these, so recorded code
runs identically to what the agent did.
"""

from __future__ import annotations

from .windows import WinHost
from .centos import CentosHost

_cache: dict[str, object] = {}


def win() -> WinHost:
    if "win" not in _cache:
        _cache["win"] = WinHost.from_env()
    return _cache["win"]  # type: ignore[return-value]


def centos() -> CentosHost:
    if "centos" not in _cache:
        _cache["centos"] = CentosHost.from_env()
    return _cache["centos"]  # type: ignore[return-value]
