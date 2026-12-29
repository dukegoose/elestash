"""Daily "is a newer Elestash available?" check. Read-only: one GET of a fixed public file, nothing about this server is sent."""
import asyncio
import logging
import re

import httpx

from . import __version__

log = logging.getLogger("elestash.updates")
URL = "https://raw.githubusercontent.com/dukegoose/elestash/main/backend/__init__.py"
CAP = 4096  # bytes read; the real file is one line
SEMVER = r"(0|[1-9]\d{0,8})\.(0|[1-9]\d{0,8})\.(0|[1-9]\d{0,8})"
_FILE = re.compile(rf'__version__ = "{SEMVER}"\n?')  # fullmatch: parsed as text, never executed
_VER = re.compile(SEMVER)


def parse_version(s: str) -> tuple[int, int, int] | None:
    m = _VER.fullmatch(s)
    return tuple(int(x) for x in m.groups()) if m else None


def parse_source(text: str) -> str | None:
    m = _FILE.fullmatch(text)
    return ".".join(m.groups()) if m else None


def is_newer(latest: str, current: str) -> bool:
    a, b = parse_version(latest), parse_version(current)
    return a is not None and b is not None and a > b


async def fetch_latest(transport: httpx.AsyncBaseTransport | None = None) -> str | None:
    """Latest version on main, or None on any problem (offline, non-200, redirect, oversize, odd content)."""
    try:
        async with asyncio.timeout(10):
            # No cookies/credentials/env proxies or netrc; redirects are never followed.
            async with httpx.AsyncClient(transport=transport, follow_redirects=False, trust_env=False, timeout=5) as c:
                async with c.stream("GET", URL) as r:
                    if r.status_code != 200:
                        return None
                    buf = b""
                    async for chunk in r.aiter_bytes():
                        buf += chunk
                        if len(buf) > CAP:
                            return None
        return parse_source(buf.decode("ascii"))
    except Exception:  # fail silently: offline is normal
        return None


async def check_once(state) -> None:
    v = await fetch_latest()
    if v:
        state.latest_version = v


async def update_loop(state, first_delay: float = 5, interval: float = 86400) -> None:
    await asyncio.sleep(first_delay)
    while True:
        try:
            await check_once(state)
        except Exception:
            log.debug("update check failed", exc_info=True)
        await asyncio.sleep(interval)


def status(state) -> dict:
    latest = state.latest_version
    return {"available": bool(latest) and is_newer(latest, __version__), "latest": latest, "current": __version__}
