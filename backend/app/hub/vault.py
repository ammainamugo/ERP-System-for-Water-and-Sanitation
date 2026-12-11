"""Secrets for the outside systems (v4.21): API keys, consumer secrets, passkeys, eTIMS communication keys.

Stored encrypted (AES-256-GCM) with a master key that lives only in the server's environment (HUB_MASTER_KEY: 32 bytes,
base64); without it secrets can only come from the environment (.env), as before. A value is never returned by the API, never
written to a log (every known value is masked by the hub's redaction) and its last characters are the only hint shown.
"""
from __future__ import annotations

import base64
import os
import secrets as _secrets

from fastapi import HTTPException

from .. import db

ENV_KEY = "HUB_MASTER_KEY"


def _key() -> bytes | None:
    raw = os.getenv(ENV_KEY, "").strip()
    if not raw:
        return None
    try:
        k = base64.b64decode(raw)
    except ValueError:
        return None
    return k if len(k) == 32 else None


def available() -> bool:
    return _key() is not None


def new_master_key() -> str:
    """A fresh master key to put in .env (shown once to the administrator setting up)."""
    return base64.b64encode(_secrets.token_bytes(32)).decode()


def put(name: str, value: str, by: str, connector: str | None = None):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    k = _key()
    if not k:
        raise HTTPException(400, f"Set {ENV_KEY} in the server's .env first (32 random bytes, base64): secrets are encrypted with it")
    if not value:
        raise HTTPException(400, "Enter the value")
    nonce = _secrets.token_bytes(12)
    enc = AESGCM(k).encrypt(nonce, value.encode(), name.encode())
    db.execute("""INSERT INTO hub_secrets (name, connector, value_enc, nonce, hint, updated_by) VALUES (%s,%s,%s,%s,%s,%s)
                  ON CONFLICT (name) DO UPDATE SET connector=EXCLUDED.connector, value_enc=EXCLUDED.value_enc, nonce=EXCLUDED.nonce,
                  hint=EXCLUDED.hint, updated_by=EXCLUDED.updated_by, updated_at=now()""",
               (name, connector, enc, nonce, ("…" + value[-3:]) if len(value) > 6 else "…", by))
    from . import core
    core.forget_secrets()


def clear(name: str):
    db.execute("DELETE FROM hub_secrets WHERE name=%s", (name,))
    from . import core
    core.forget_secrets()


def get(name: str) -> str | None:
    """The secret: from the vault when it is there, else the environment."""
    r = db.fetch_one("SELECT value_enc, nonce FROM hub_secrets WHERE name=%s", (name,))
    if r and _key():
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        try:
            return AESGCM(_key()).decrypt(bytes(r["nonce"]), bytes(r["value_enc"]), name.encode()).decode()
        except Exception:  # noqa: BLE001 - a changed master key: fall back to the environment
            pass
    v = os.getenv(name)
    return v if v else None


def where(name: str) -> dict:
    r = db.fetch_one("SELECT hint, updated_by, updated_at FROM hub_secrets WHERE name=%s", (name,))
    if r:
        return {"set": True, "source": "vault", **r}
    return {"set": bool(os.getenv(name)), "source": "environment" if os.getenv(name) else None}


def all_values() -> list[str]:
    """Every secret value currently known (for redaction only; never sent anywhere)."""
    out = []
    names = [r["name"] for r in db.fetch_all("SELECT name FROM hub_secrets")]
    from . import core
    for c in core.CONNECTORS.values():
        names += list(c.secrets)
    for n in set(names):
        v = get(n)
        if v and len(v) >= 4:
            out.append(v)
    return out
