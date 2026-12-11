"""Client address and simple in-process rate limits (v4.11.1).

The client address comes from the connection uvicorn reports. Uvicorn replaces it with the X-Forwarded-For value only when
the request arrives from a trusted proxy (FORWARDED_ALLOW_IPS, default 127.0.0.1), so a browser cannot choose its own
address by sending that header. Every front door runs in one process (app.serve), so one in-memory counter covers them all.
"""
import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException

_lock = threading.Lock()
_hits: dict[str, deque] = defaultdict(deque)


def client_ip(request=None, scope=None) -> str | None:
    """The caller's address (already proxy-resolved by uvicorn when the proxy is trusted)."""
    if request is not None:
        return request.client.host if request.client else None
    c = (scope or {}).get("client")
    return c[0] if c else None


def hit(key: str, limit: int, seconds: int) -> bool:
    """Count one event for `key`; False when more than `limit` happened in the last `seconds`."""
    now = time.monotonic()
    with _lock:
        q = _hits[key]
        while q and q[0] < now - seconds:
            q.popleft()
        if len(q) >= limit:
            return False
        q.append(now)
        if len(_hits) > 50_000:                     # keep memory bounded
            for k in [k for k, v in _hits.items() if not v or v[-1] < now - 3600][:10_000]:
                _hits.pop(k, None)
        return True


def limit(key: str, n: int, seconds: int, message: str = "Too many requests: please wait a few minutes and try again"):
    if not hit(key, n, seconds):
        raise HTTPException(429, message)
