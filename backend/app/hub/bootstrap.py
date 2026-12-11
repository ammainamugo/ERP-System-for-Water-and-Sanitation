"""First start of the hub on an installation configured through .env before v4.21: switch on the connectors whose credentials
are already there, so nothing stops working at the upgrade (once; afterwards Integrations decides)."""
from __future__ import annotations

import os

from .. import db

_done = False


def ensure():
    global _done
    if _done:
        return
    try:
        if os.getenv("AT_USERNAME") and os.getenv("AT_API_KEY") and not db.fetch_one("SELECT 1 FROM hub_connectors WHERE key='sms_at'"):
            mode = "SANDBOX" if os.getenv("AT_USERNAME") == "sandbox" else "LIVE"
            db.execute("""INSERT INTO hub_connectors (key, enabled, mode, priority, settings, updated_by)
                          VALUES ('sms_at', TRUE, %s, 10, '{}'::jsonb, 'upgrade v4.21') ON CONFLICT (key) DO NOTHING""", (mode,))
        if os.getenv("MPESA_CALLBACK_TOKEN"):
            for k in ("mpesa_c2b", "mpesa_stk"):
                db.execute("""INSERT INTO hub_connectors (key, enabled, mode, priority, settings, updated_by)
                              VALUES (%s, TRUE, 'LIVE', 10, '{}'::jsonb, 'upgrade v4.21') ON CONFLICT (key) DO NOTHING""", (k,))
        _done = True
    except Exception:  # noqa: BLE001 - before the tables exist
        pass
