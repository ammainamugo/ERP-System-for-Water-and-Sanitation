"""Runtime settings, read from environment variables."""
import os
from pathlib import Path

# Database connection. Separate values are used so the password may contain
# any character (@ # / : etc.). DATABASE_URL, if set, takes precedence.
DATABASE_URL = os.getenv("DATABASE_URL", "")
DB_PARAMS = {
    "host": os.getenv("DB_HOST", "localhost"),
    "port": os.getenv("DB_PORT", "5432"),
    "dbname": os.getenv("DB_NAME", "billing"),
    "user": os.getenv("DB_USER", "billing"),
    "password": os.getenv("DB_PASSWORD", "billing"),
}

DATA_DIR = Path(os.getenv("DATA_DIR", "/data"))
UPLOAD_DIR = DATA_DIR / "uploads"
INBOX_DIR = Path(os.getenv("INBOX_DIR", str(DATA_DIR / "inbox")))
INBOX_DONE_DIR = INBOX_DIR / "processed"
INBOX_FAILED_DIR = INBOX_DIR / "failed"

# Seconds between scans of the inbox folder. 0 disables the watcher.
INBOX_POLL_SECONDS = int(os.getenv("INBOX_POLL_SECONDS", "20"))

# Billing rule switch (see engine/rules.py, Case 1):
#   True  -> Water & Sewer, ON, READING=ACTUAL, CONSUMPTION=0 bills sewer on the
#            average of the last 6 TRUE ACTUAL consumptions (cur - prev > 0).
#            This is what billing_analysis_calculator_v5.py does.
#   False -> same accounts use the latest 6 ACTUAL records incl. zero months (v3).
USE_TRUE_ACTUAL_AVERAGE = os.getenv("USE_TRUE_ACTUAL_AVERAGE", "true").lower() in (
    "1", "true", "yes",
)

# Month-on-month exception thresholds for the pre-billing analysis.
SPIKE_PCT = float(os.getenv("SPIKE_PCT", "1.0"))      # +100% vs last month
SPIKE_MIN_M3 = float(os.getenv("SPIKE_MIN_M3", "20"))  # and at least 20 m3 more
DROP_PCT = float(os.getenv("DROP_PCT", "-0.5"))
# Sewer-only accounts: flag a sewer bill that moves more than this share against last month
# (and by at least SEWER_SHIFT_MIN_KES) - they are billed by register, so the bill should be steady.
SEWER_SHIFT_PCT = float(os.getenv("SEWER_SHIFT_PCT", "0.2"))
SEWER_SHIFT_MIN_KES = float(os.getenv("SEWER_SHIFT_MIN_KES", "500"))       # -50% vs last month

for d in (UPLOAD_DIR, INBOX_DIR, INBOX_DONE_DIR, INBOX_FAILED_DIR):
    d.mkdir(parents=True, exist_ok=True)

# Company details printed on bills, ledgers and statements (override in .env)
COMPANY = {
    "name": os.getenv("COMPANY_NAME", "Naivasha Water And Sanitation Company Limited."),
    "short": os.getenv("COMPANY_SHORT", "NAIVASHA WATER & SANITATION COMPANY LTD"),
    "bill_title": os.getenv("COMPANY_BILL_TITLE", "NAIVASHA WATER BILL"),
    "po_box": os.getenv("COMPANY_PO_BOX", "P.O.Box 321-20117"),
    "town": os.getenv("COMPANY_TOWN", "Naivasha,Kenya"),
    "phone": os.getenv("COMPANY_PHONE", "0705 877770"),
    "phone_2": os.getenv("COMPANY_PHONE_2", "020 234807"),
    "email": os.getenv("COMPANY_EMAIL", "info@naivashawater.co.ke"),
    "website": os.getenv("COMPANY_WEBSITE", "https://www.naivashawater.co.ke/"),
    "location": os.getenv("COMPANY_LOCATION", "NAIVASHA"),
    "paybill": os.getenv("COMPANY_PAYBILL", "641771"),
    "slogan": os.getenv("COMPANY_SLOGAN", "With you forever"),
}

# ---- uploads (v4.11.1): a size limit and a safe file name for every uploaded file
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "200"))


def safe_name(filename: str | None) -> str:
    """The base name only, with anything but letters, digits, dot, dash and underscore replaced (no ../, no slashes)."""
    import re
    base = re.split(r"[\\/]", str(filename or "file"))[-1]
    base = re.sub(r"[^A-Za-z0-9._-]+", "_", base).lstrip(".") or "file"
    return base[:120]


def save_upload(src, dest: Path):
    """Copy an uploaded file to `dest`, refusing it (and removing the part written) once it passes MAX_UPLOAD_MB."""
    from fastapi import HTTPException
    limit, n = MAX_UPLOAD_MB * 1024 * 1024, 0
    try:
        with open(dest, "wb") as f:
            while chunk := src.read(1024 * 1024):
                n += len(chunk)
                if n > limit:
                    raise HTTPException(413, f"The file is larger than {MAX_UPLOAD_MB} MB")
                f.write(chunk)
    except BaseException:
        dest.unlink(missing_ok=True)
        raise
