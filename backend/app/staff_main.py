"""Employee mobile app server (v4.4): the installable phone app for field and office staff, on its own port.

Only the APIs the phone needs are reachable here, every request goes through the same sign-in and rights checks as the
back office, the person's profile must carry the 'Employee mobile app' right, and a phone the administrator has
blocked is refused."""
import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import db, mobile
from .auth import api as auth_api
from .auth.middleware import AuthMiddleware
from .cis import api as cis_api
from .cis import api_coll as cis_coll_api
from .cis import api_integrity as cis_int_api
from .cis import api_m2c as cis_m2c_api
from .cis import api_ops as cis_ops_api
from .cis import api_cust as cis_cust_api
from .crm import api as crm_api

ALLOWED = ("/api/auth/", "/api/health", "/api/mobile/", "/api/cis/field", "/api/cis/routes", "/api/cis/readings", "/api/cis/photos/",
           "/api/cis/field-jobs", "/api/cis/my-approvals", "/api/cis/collections/", "/api/cis/integrity/cases", "/api/cis/debt/",
           "/api/cis/refunds", "/api/crm/tasks", "/api/crm/tickets/", "/api/cis/accounts/options", "/api/cis/staff", "/api/cis/connections",
           "/api/cis/cycles", "/api/cis/map", "/api/cis/meters", "/api/cis/repairs", "/api/cis/materials", "/api/public/maps/",
           "/api/gl/erp/journals/", "/api/approvals/inbox", "/api/approvals/delegations",   # v4.19: journals and the inbox on the phone
           "/api/cash/my/",                                                                 # v4.22: my imprests on the phone
           "/api/budget/requisitions",
           "/api/receivables/my",
           "/api/fixed-assets/scan/", "/api/fixed-assets/counts", "/api/fixed-assets/assets/",
           "/api/inventory/my/", "/api/inventory/scan/", "/api/inventory/requests", "/api/inventory/counts", "/api/inventory/costs",   # v4.29
           "/api/fleet/my/",
           "/api/people/my/", "/api/insight/dashboards",                                  # v4.32: my role dashboard
                                                                         # v4.31: payslips, P9, leave, my details
           "/api/ops/my/", "/api/ops/logs", "/api/ops/tests", "/api/ops/works", "/api/ops/params")   # v4.31: driver and technician jobs, plant logs                                                               # v4.30             # v4.26: scan a label, verify, record maintenance                                                           # v4.25: my staff debts on the phone                                                      # v4.23: requisitions on the phone

app = FastAPI(title="Employee mobile app", version="4.32.0", docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(mobile.router)
from . import maps as _maps  # noqa: E402
app.include_router(_maps.public)
app.include_router(cis_m2c_api.router)
app.include_router(cis_coll_api.router)
app.include_router(cis_int_api.router)
app.include_router(cis_ops_api.router)
app.include_router(cis_cust_api.router)
app.include_router(crm_api.router)
app.include_router(cis_api.router)
app.include_router(auth_api.router)
from . import gl_erp_api as _gl_erp  # noqa: E402  v4.19: approve ledger journals on the phone (only /journals/ is let through)
app.include_router(_gl_erp.router)
from .approvals import api as _approvals_api  # noqa: E402
app.include_router(_approvals_api.router)
from .cis import approval_feed as _feed  # noqa: E402,F401  what waits, for the inbox
from .cash import api as _cash_api  # noqa: E402  v4.22: my imprests (only /api/cash/my/ is let through)
from .cis import cash_feed as _cash_feed  # noqa: E402,F401
app.include_router(_cash_api.router)
from .budgetctl import api as _budget_api  # noqa: E402  v4.23: requisitions (only /api/budget/requisitions is let through)
app.include_router(_budget_api.router)
from .receivables import api as _ar_api  # noqa: E402  v4.25: only /api/receivables/my is let through
app.include_router(_ar_api.router)
from .fixedassets import api as _fa_api  # noqa: E402  v4.26: asset scan and verification counts on the phone
app.include_router(_fa_api.router)
from .inventory import api as _inv_api  # noqa: E402  v4.29: materials requests, issuing by scanning, stock takes on the phone
app.include_router(_inv_api.router)
from .fleet import api as _fleet_api  # noqa: E402  v4.30: trips on the phone
app.include_router(_fleet_api.router)
from .people import api as _people_api  # noqa: E402  v4.31: me (payslips, leave)
app.include_router(_people_api.router)
from .operations import api as _ops_api  # noqa: E402  v4.31: plant logs, exhauster and work-order jobs
app.include_router(_ops_api.router)
from .reporting import api as _insight_api  # noqa: E402  v4.32: the role dashboard on the phone
app.include_router(_insight_api.router)


class Gate:
    """Inside the sign-in check: only the phone's APIs, only with the mobile right, only from an unblocked phone."""
    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith("/api/"):
            return await self.inner(scope, receive, send)
        path = scope["path"]
        if not path.startswith(ALLOWED):
            return await JSONResponse({"detail": "Not available in the mobile app"}, status_code=404)(scope, receive, send)
        user = (scope.get("state") or {}).get("user")
        if user and not path.startswith(("/api/auth/", "/api/health")):
            if "view" not in (user.get("rights") or {}).get("mobile_app", []):
                return await JSONResponse({"detail": "Your profile does not include the employee mobile app: ask the administrator", "no_mobile": True},
                                          status_code=403)(scope, receive, send)
            dev = dict(scope.get("headers") or []).get(b"x-device-id", b"").decode()
            if not dev:
                return await JSONResponse({"detail": "Open the staff app on a registered phone (no device id was sent)"}, status_code=428)(scope, receive, send)
            if path != "/api/mobile/device":                   # registering is the one call an unknown phone may make
                d = db.fetch_one("SELECT blocked FROM sys_devices WHERE username=%s AND device_id=%s", (user["username"], dev))
                if not d:
                    return await JSONResponse({"detail": "Open the staff app again to register this phone"}, status_code=428)(scope, receive, send)
                if d["blocked"]:
                    return await JSONResponse({"detail": "This phone has been blocked by the administrator"}, status_code=403)(scope, receive, send)
        return await self.inner(scope, receive, send)


app.add_middleware(Gate)           # inner
app.add_middleware(AuthMiddleware)  # outer: signs the user in first


@app.get("/api/health")
def health():
    db.fetch_one("SELECT 1 x")
    return {"ok": True, "server": "staff-mobile"}


STATIC_DIR = Path(os.getenv("STATIC_DIR", Path(__file__).resolve().parents[1] / "static"))
if STATIC_DIR.exists():
    app.mount("/assets", StaticFiles(directory=STATIC_DIR / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path == "api" or path.startswith("api/"):          # an API address that does not exist: JSON 404, not the page
            return JSONResponse({"detail": "Not found"}, status_code=404)
        from .web import static_file
        f = static_file(STATIC_DIR, path)
        if f and f.suffix != ".html":
            return FileResponse(f)
        return FileResponse(STATIC_DIR / "staff.html")
