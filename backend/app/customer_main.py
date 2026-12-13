"""Customer-facing servers (v4.4, v4.7): the public website and web self-service portal (port 8001) and the customer mobile
app (port 8003). Both are built by build() with the same customer APIs, rules and database as the back office; only the page
they open differs. They expose ONLY the customer and public APIs: staff screens and staff APIs do not exist on these ports, so
they can face the internet while the back office stays on the internal network."""
import os
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import access, db
from .cis import api_account as cis_account_api
from .cis import api_integrity as cis_int_api
from .cis import api_mkt as cis_mkt_api
from .crm import api as crm_api
from .portal import api as portal_api
from .portal import selfservice as selfservice_api
from .portal import site as site_api

STATIC_DIR = Path(os.getenv("STATIC_DIR", Path(__file__).resolve().parents[1] / "static"))


def build(entry: str = "customer.html", title: str = "Customer website & portal", server: str = "customer") -> FastAPI:
    app = FastAPI(title=title, version="4.31.0", docs_url=None, redoc_url=None, openapi_url=None)
    app.include_router(site_api.router)
    from . import maps as _maps
    app.include_router(_maps.public)          # v4.10.1 map config and directions (our routing server)
    app.include_router(crm_api.public)
    app.include_router(crm_api.portal)          # before the portal's own routes
    app.include_router(selfservice_api.router)  # v4.6 self-service on the one ledger
    app.include_router(portal_api.router)
    app.include_router(cis_int_api.public)      # receipt verification and payer consent
    app.include_router(cis_mkt_api.public)      # payment tag look-up
    app.include_router(cis_account_api.public)  # signed document links (bills sent by SMS)

    @app.middleware("http")
    async def headers(request, call_next):
        path = request.url.path
        if path.startswith("/api/") and not path.startswith(("/api/public/", "/api/portal/", "/api/health")):
            return JSONResponse({"detail": "Not found"}, status_code=404)
        r = await call_next(request)
        r.headers["X-Content-Type-Options"] = "nosniff"
        r.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        r.headers["X-Frame-Options"] = "DENY"
        return r

    @app.get("/api/health")
    def health():
        db.fetch_one("SELECT 1 x")
        return {"ok": True, "server": server}

    @app.get("/api/public/links")
    def links(request: Request):
        """The other customer door (web portal ↔ app), for 'Get the app' / 'Open the website' links."""
        u = access.all_urls(request)
        return {"portal": u["portal"]["url"], "customer_app": u["customer_app"]["url"]}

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
            return FileResponse(STATIC_DIR / entry)
    return app


app = build("customer.html", "Customer website & portal", "customer")
customer_app = build("app.html", "Customer mobile app", "customer_app")
