"""Where each front door lives (v4.7). One process, one database, four ports:

    main          APP_PORT           8000   back office (ERP) for staff on the office network / VPN
    portal        CUSTOMER_PORT      8001   customer website + web self-service portal (internet-facing)
    staff         STAFF_PORT         8002   technician / staff mobile app (installable)
    customer_app  CUSTOMER_APP_PORT  8003   customer mobile app (installable, phone-first)

Public addresses can be set explicitly (MAIN_URL, PORTAL_URL, STAFF_APP_URL, CUSTOMER_APP_URL — e.g. behind a reverse proxy with
domain names); otherwise they are worked out from the address the browser used, with the port swapped."""
import os

PORTS = {"main": ("APP_PORT", 8000), "portal": ("CUSTOMER_PORT", 8001), "staff": ("STAFF_PORT", 8002), "customer_app": ("CUSTOMER_APP_PORT", 8003)}
ENV_URL = {"main": "MAIN_URL", "portal": "PORTAL_URL", "staff": "STAFF_APP_URL", "customer_app": "CUSTOMER_APP_URL"}
LABEL = {"main": "Back office (ERP)", "portal": "Customer website & web portal", "staff": "Technician / staff mobile app",
         "customer_app": "Customer mobile app"}


def port(key: str) -> int:
    """The port people reach: PUBLIC_<X> when the container maps it elsewhere, else the port the app listens on."""
    env, default = PORTS[key]
    return int(os.getenv("PUBLIC_" + env) or os.getenv(env) or default)


def url(key: str, request=None) -> str:
    fixed = os.getenv(ENV_URL[key])
    if fixed:
        return fixed.rstrip("/")
    scheme, host = "http", "localhost"
    if request is not None:
        scheme = request.headers.get("x-forwarded-proto") or request.url.scheme
        host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.hostname or "localhost").split(",")[0].strip()
        if host.startswith("["):                       # IPv6 literal
            host = host[: host.index("]") + 1]
        else:
            host = host.split(":")[0]
    return f"{scheme}://{host}:{port(key)}"


def all_urls(request=None) -> dict:
    return {k: {"url": url(k, request), "port": port(k), "label": LABEL[k]} for k in PORTS}
