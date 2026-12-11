"""Start every front door at once (v4.4, v4.7):

    back office (ERP, staff web)       APP_PORT           default 8000   app.main:app
    customer website & web portal      CUSTOMER_PORT      default 8001   app.customer_main:app
    technician / staff mobile app      STAFF_PORT         default 8002   app.staff_main:app
    customer mobile app                CUSTOMER_APP_PORT  default 8003   app.customer_main:customer_app

    python -m app.serve                      # all four
    python -m app.serve --only main,customer # some of them
The back office starts first (it prepares the database and runs the background engines); the others share it."""
import argparse
import asyncio
import os

import uvicorn


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default=os.getenv("HOST", "0.0.0.0"))
    ap.add_argument("--only", default=os.getenv("SERVE_ONLY", "main,customer,staff,app"))
    a = ap.parse_args()
    want = {x.strip() for x in a.only.split(",") if x.strip()}
    from .main import app as main_app
    servers = []
    if "main" in want:
        servers.append(uvicorn.Server(uvicorn.Config(main_app, host=a.host, port=int(os.getenv("APP_PORT", "8000")), proxy_headers=True)))
    if "customer" in want:
        from .customer_main import app as customer_app
        servers.append(uvicorn.Server(uvicorn.Config(customer_app, host=a.host, port=int(os.getenv("CUSTOMER_PORT", "8001")), proxy_headers=True,
                                                     lifespan="off")))
    if "staff" in want:
        from .staff_main import app as staff_app
        servers.append(uvicorn.Server(uvicorn.Config(staff_app, host=a.host, port=int(os.getenv("STAFF_PORT", "8002")), proxy_headers=True,
                                                     lifespan="off")))
    if "app" in want:
        from .customer_main import customer_app
        servers.append(uvicorn.Server(uvicorn.Config(customer_app, host=a.host, port=int(os.getenv("CUSTOMER_APP_PORT", "8003")), proxy_headers=True,
                                                     lifespan="off")))
    for s in servers[1:]:
        s.install_signal_handlers = lambda: None      # one set of signal handlers (the first server's) stops them all

    async def run(s):
        await s.serve()
        for o in servers:                              # when one stops (Ctrl+C, SIGTERM), stop the others too
            o.should_exit = True
    await asyncio.gather(*(run(s) for s in servers))


if __name__ == "__main__":
    asyncio.run(main())
