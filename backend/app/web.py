"""Response hardening and speed: security headers on every response, long caching for fingerprinted assets,
no caching for the app shell and API data, gzip for large responses (added in main)."""
from pathlib import Path


def static_file(root: Path, path: str) -> Path | None:
    """The file under `root` that `path` names, or None. Refuses anything that resolves outside `root`
    (../, encoded %2F.., absolute paths, symlinks out of the folder)."""
    if not path or "\x00" in path:
        return None
    base = root.resolve()
    try:
        f = (base / path.lstrip("/\\")).resolve()
    except (OSError, ValueError):
        return None
    if f != base and base not in f.parents:
        return None
    return f if f.is_file() else None

SECURITY = [
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"SAMEORIGIN"),
    (b"referrer-policy", b"strict-origin-when-cross-origin"),   # v4.10: map tile servers need the Referer (origin only)
    (b"permissions-policy", b"geolocation=(self), camera=(self), microphone=()"),
    (b"cross-origin-opener-policy", b"same-origin"),
]


class WebHeaders:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope["path"]
        headers = {k.decode().lower(): v.decode(errors="replace") for k, v in scope.get("headers", [])}
        https = scope.get("scheme") == "https" or headers.get("x-forwarded-proto") == "https"

        async def wrapped(msg):
            if msg["type"] == "http.response.start":
                h = [x for x in msg.get("headers", []) if x[0].lower() != b"cache-control" or not path.startswith("/assets/")]
                names = {k.lower() for k, _ in h}
                h += [x for x in SECURITY if x[0] not in names]
                if https:
                    h.append((b"strict-transport-security", b"max-age=31536000; includeSubDomains"))
                if path.startswith("/assets/"):            # file names carry a content hash: cache for a year
                    h.append((b"cache-control", b"public, max-age=31536000, immutable"))
                elif path.startswith("/api/") and b"cache-control" not in names:
                    h.append((b"cache-control", b"no-store"))
                elif not path.startswith("/api/") and b"cache-control" not in names:
                    h.append((b"cache-control", b"no-cache"))   # index.html: always check for a new version
                msg["headers"] = h
            await send(msg)
        return await self.app(scope, receive, wrapped)
