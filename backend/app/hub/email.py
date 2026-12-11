"""Email on the hub (v4.24): SMTP (any provider: Office 365, Google Workspace, a local relay) and a simulator. Work is queued in the
hub outbox (job "email") so an outage delays mail without losing it; attachments travel as document-library ids, never as bytes in
the queue."""
from __future__ import annotations

import os
import smtplib
from email.message import EmailMessage

from . import core, vault
from .core import Connector, Rejected, Unavailable

SIM_SENT: list[dict] = []
_ATTACH = {}                                       # resolver: fn(attachment dict) -> (filename, mime, bytes); set by the document library user


def attachments_from(fn):
    _ATTACH["fn"] = fn
    return fn


def _smtp(c: Connector, s: dict, p: dict, op: str):
    host = s.get("host") or os.getenv("SMTP_HOST")
    if not host:
        raise Unavailable("the SMTP host is not set")
    port = int(s.get("port") or os.getenv("SMTP_PORT") or 587)
    m = _message(s, p)
    try:
        with (smtplib.SMTP_SSL if port == 465 else smtplib.SMTP)(host, port, timeout=20) as srv:
            if port != 465:
                srv.starttls()
            user = vault.get("SMTP_USER")
            if user:
                srv.login(user, vault.get("SMTP_PASSWORD") or "")
            srv.send_message(m)
    except smtplib.SMTPRecipientsRefused as e:
        raise Rejected(f"recipient refused: {list(e.recipients)[:1]}") from None
    except (OSError, smtplib.SMTPServerDisconnected) as e:
        raise Unavailable(str(e)) from None
    return {"ref": m["Message-ID"]}


def _message(s: dict, p: dict) -> EmailMessage:
    m = EmailMessage()
    m["From"] = s.get("from") or os.getenv("SMTP_FROM") or "noreply@localhost"
    m["To"] = p["to"]
    if p.get("cc"):
        m["Cc"] = p["cc"]
    m["Subject"] = p["subject"]
    m.set_content(p["text"])
    if p.get("html"):
        m.add_alternative(p["html"], subtype="html")
    for a in p.get("attachments") or []:
        name, mime, data = _ATTACH["fn"](a) if "fn" in _ATTACH else (a.get("name"), "application/octet-stream", b"")
        main, sub = (mime or "application/octet-stream").split("/", 1)
        m.add_attachment(data, maintype=main, subtype=sub, filename=name)
    return m


def _sim(c: Connector, s: dict, p: dict, op: str):
    if s.get("simulate_down"):
        raise Unavailable("simulated outage")
    if str(p.get("to", "")).endswith("@invalid.example"):
        raise Rejected("the simulator refuses @invalid.example")
    msg = _message(s, p)
    SIM_SENT.append({**p, "attachment_names": [a.get_filename() for a in msg.iter_attachments()]})
    return {"ref": f"SIM-MAIL-{len(SIM_SENT):06d}"}


core.register(Connector("email_smtp", "Email (SMTP)", "MESSAGING", "email", secrets=("SMTP_USER", "SMTP_PASSWORD"),
                        settings={"host": "SMTP host (blank: SMTP_HOST in .env)", "port": "Port (587 STARTTLS, 465 SSL)", "from": "From address"},
                        defaults={"port": 587}, send=_smtp, note="Remittance advices, withholding certificates and statements to suppliers."))
core.register(Connector("email_sim", "Email simulator", "MESSAGING", "email", settings={"simulate_down": "Simulate an outage"},
                        defaults={"simulate_down": False}, send=_sim, note="For tests and demonstrations: keeps the messages instead of sending them."))


@core.handler("email")
def _handle(row: dict):
    provider, res = core.dispatch("email", "send", row["payload"], row["id"])
    return {"provider": provider, **(res or {})}


def queue(to: str, subject: str, text: str, attachments: list[dict] | None = None, key: str | None = None, ref_kind: str | None = None,
          ref: str | None = None, by: str = "system", html: str | None = None) -> int:
    return core.enqueue("email", "send", {"to": to, "subject": subject, "text": text, "html": html, "attachments": attachments or []},
                        key, ref_kind, ref, by)
