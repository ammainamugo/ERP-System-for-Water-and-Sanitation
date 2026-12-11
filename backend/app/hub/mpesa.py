"""M-Pesa (Daraja) on the hub (v4.21): the paybill confirmation and STK-push callbacks come in through the hub (stored raw,
idempotent on the M-Pesa transaction / checkout id, optional IP allow-list of Safaricom's servers); the processing stays in the
customer system's Payments Hub, which registers the handlers."""
from __future__ import annotations

from . import core
from .core import Connector

# Safaricom's published callback addresses (check the Daraja portal before enforcing)
SAFARICOM_IPS = ["196.201.214.200", "196.201.214.206", "196.201.213.114", "196.201.214.207", "196.201.214.208", "196.201.213.44",
                 "196.201.212.127", "196.201.212.138", "196.201.212.129", "196.201.212.136", "196.201.212.74", "196.201.212.69"]
_IN = {"ip_allowlist": "Addresses allowed to call (comma separated)", "enforce_ip_allowlist": "Refuse calls from other addresses (true / false)"}

core.register(Connector("mpesa_c2b", "M-Pesa paybill confirmations (C2B)", "PAYMENTS", "mpesa_in", "IN",
                        secrets=("MPESA_CALLBACK_TOKEN",), settings=_IN, defaults={"ip_allowlist": ",".join(SAFARICOM_IPS), "enforce_ip_allowlist": False},
                        note="Each confirmation is stored first and posted once, however many times Safaricom sends it."))
core.register(Connector("mpesa_stk", "M-Pesa payment prompts (STK callbacks)", "PAYMENTS", "mpesa_in", "IN",
                        secrets=("MPESA_CALLBACK_TOKEN",), settings=_IN, defaults={"ip_allowlist": ",".join(SAFARICOM_IPS), "enforce_ip_allowlist": False}))
core.register(Connector("mpesa_daraja", "M-Pesa Daraja (payment prompts out)", "PAYMENTS", "mpesa_out", "OUT",
                        secrets=("MPESA_CONSUMER_KEY", "MPESA_CONSUMER_SECRET", "MPESA_PASSKEY"),
                        settings={"shortcode": "Paybill / till", "callback_url": "Public address of this system"},
                        note="MPESA_SANDBOX_AUTOPAY must never be switched on in production."))
