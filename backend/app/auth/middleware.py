"""ASGI middleware: sign-in check, rights check and audit trail for every /api request."""
import json
import time
from http.cookies import SimpleCookie

from anyio import to_thread

from . import core

PUBLIC = {"/api/auth/login", "/api/auth/status", "/api/auth/setup", "/api/health"}
ANY_USER = {"/api/auth/me", "/api/auth/logout", "/api/auth/password", "/api/auth/track"}
# while a password must be changed only these work
CHANGE_ONLY = {"/api/auth/me", "/api/auth/logout", "/api/auth/password"}
BY_FIELDS = ("by", "reviewed_by", "created_by", "approved_by", "uploaded_by", "decided_by", "requested_by")


def _ip(scope, headers):
    """uvicorn has already replaced the client with X-Forwarded-For when (and only when) the proxy is trusted."""
    c = scope.get("client")
    return c[0] if c else None


async def _send_json(send, status, body):
    data = json.dumps(body).encode()
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(data)).encode())]})
    await send({"type": "http.response.body", "body": data})


class AuthMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith("/api/"):
            return await self.app(scope, receive, send)
        path, method = scope["path"], scope["method"]
        headers = {k.decode().lower(): v.decode(errors="replace") for k, v in scope.get("headers", [])}
        ip, ua = _ip(scope, headers), headers.get("user-agent", "")
        if path in PUBLIC or path.startswith(("/api/public/", "/api/portal/", "/api/integration/")):   # /api/integration: API key, checked in the route
            return await self.app(scope, receive, send)
        token = None
        if "cookie" in headers:
            c = SimpleCookie()
            try:
                c.load(headers["cookie"])
                token = c[core.COOKIE].value if core.COOKIE in c else None
            except Exception:  # noqa: BLE001
                token = None
        user = await to_thread.run_sync(core.session_user, token)
        if not user:
            return await _send_json(send, 401, {"detail": "Please sign in"})
        if user["must_change"] and path not in CHANGE_ONLY:
            return await _send_json(send, 403, {"detail": "Change your password first", "must_change": True})
        module, action = core.classify(method, path)
        if module == core.UNMAPPED and path not in ANY_USER:
            await to_thread.run_sync(lambda: core.audit_write(
                user["id"], user["username"], "DENIED", None, method, path, scope.get("query_string", b"").decode(),
                403, None, ip, ua, "no access rule"))
            return await _send_json(send, 403, {"detail": "This screen has no access rule yet. Ask ICT to add one."})
        if path not in ANY_USER and module is not None:
            ok = core.allowed(user, module, action) or (module == "dashboard" and action == "view") or module in core.SELF_CHECKED
            if not ok:
                await to_thread.run_sync(lambda: core.audit_write(
                    user["id"], user["username"], "DENIED", module, method, path, scope.get("query_string", b"").decode(),
                    403, None, ip, ua, f"needs {action}"))
                label = core.MODULES.get(module, (module,))[0]  # noqa
                return await _send_json(send, 403, {"detail": f"Your profile ({user['profile']}) does not allow you to {action} in “{label}”."})

        # body: buffered for mutations so it can be logged and the acting user stamped on it
        body = b""
        is_mut = method not in ("GET", "HEAD", "OPTIONS")
        ctype = headers.get("content-type", "")
        if is_mut:
            more = True
            while more:
                msg = await receive()
                body += msg.get("body", b"")
                more = msg.get("more_body", False)
            if "application/json" in ctype and body:
                try:
                    obj = json.loads(body)
                    if isinstance(obj, dict):
                        for k in BY_FIELDS:
                            if k in obj:
                                obj[k] = user["username"]
                        body = json.dumps(obj).encode()
                except ValueError:
                    pass

        # the signed-in user replaces any X-User sent by the browser
        new_headers = [(k, v) for k, v in scope.get("headers", []) if k.lower() not in (b"x-user", b"content-length")]
        new_headers.append((b"x-user", user["username"].encode()))
        if is_mut:
            new_headers.append((b"content-length", str(len(body)).encode()))
        else:
            cl = headers.get("content-length")
            if cl:
                new_headers.append((b"content-length", cl.encode()))
        scope = {**scope, "headers": new_headers, "state": {**scope.get("state", {}), "user": user}}

        sent = False

        async def replay():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        status = {"code": 500}

        async def capture(msg):
            if msg["type"] == "http.response.start":
                status["code"] = msg["status"]
            await send(msg)

        t0 = time.monotonic()
        try:
            await self.app(scope, replay if is_mut else receive, capture)
        finally:
            query = scope.get("query_string", b"").decode()
            log_it = is_mut or core.DOWNLOAD.search(path) or core.VIEW_LOGGED.search(path)
            if log_it and not path.startswith("/api/auth/"):
                act = ("EXPORT" if not is_mut else action.upper()) if module else "VIEW"
                if not is_mut and core.VIEW_LOGGED.search(path) and not core.DOWNLOAD.search(path):
                    act = "VIEW"
                if status["code"] == 403:
                    act = "DENIED"
                if is_mut:
                    detail = body.decode(errors="replace") if "json" in ctype or "urlencoded" in ctype else \
                        (f"file upload ({len(body):,} bytes)" if body else None)
                else:
                    detail = None
                ms = int((time.monotonic() - t0) * 1000)
                await to_thread.run_sync(lambda: core.audit_write(
                    user["id"], user["username"], act, module, method, path, query, status["code"], ms, ip, ua, detail))
