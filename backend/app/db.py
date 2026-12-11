"""Thin PostgreSQL helpers (psycopg 3)."""
import logging
import os
import threading
from contextlib import contextmanager
from pathlib import Path

import pandas as pd
import psycopg
from psycopg.rows import dict_row

from .config import DATABASE_URL, DB_PARAMS

SCHEMA_FILE = Path(__file__).with_name("schema.sql")

DEFAULT_ZONES = [
    # zone, scheme, report_group
    ("CBD", "CENTRAL", "CENTRAL"),
    ("CCCR", "CENTRAL", "CENTRAL"),
    ("KABATI", "CENTRAL", "CENTRAL"),
    ("KIHOTO", "CENTRAL", "CENTRAL"),
    ("SITE & SERVICE", "CENTRAL", "CENTRAL"),
    ("EXHAUSTER", "CENTRAL", "CENTRAL"),
    ("HOPEWELL", "CENTRAL", "HOPEWELL"),
    ("LAKEVIEW", "CENTRAL", "LAKEVIEW"),
    ("KAYOLE", "EASTERN", "EASTERN"),
    ("IHINDU", "EASTERN", "EASTERN"),
    ("KINAMBA", "EASTERN", "EASTERN"),
    ("HELLS GATE", "SOUTHERN", "SOUTHERN"),
    ("KAMERE", "SOUTHERN", "SOUTHERN"),
    ("LONGONOT", "SOUTHERN", "SOUTHERN"),
    ("MAI MAHIU", "SOUTHERN", "SOUTHERN"),
]


def _direct():
    """A fresh connection (used before the pool exists, or when every pooled connection is busy)."""
    if DATABASE_URL:
        return psycopg.connect(DATABASE_URL, prepare_threshold=None)
    return psycopg.connect(**DB_PARAMS, prepare_threshold=None)


# v4.11.1: connections are reused from a pool instead of opened for every query (each sign-in check used to open one)
POOL_MAX = int(os.getenv("DB_POOL_MAX", "30"))
POOL_WAIT = float(os.getenv("DB_POOL_WAIT_SECONDS", "3"))
_pool = None
_pool_lock = threading.Lock()


def _get_pool():
    global _pool
    if _pool is None and POOL_MAX > 0:
        with _pool_lock:
            if _pool is None:
                from psycopg_pool import ConnectionPool
                kwargs = {"prepare_threshold": None} if DATABASE_URL else {**DB_PARAMS, "prepare_threshold": None}
                _pool = ConnectionPool(DATABASE_URL or "", kwargs=kwargs, min_size=1, max_size=POOL_MAX, max_idle=300,
                                       check=ConnectionPool.check_connection, name="billing", open=True)
    return _pool


@contextmanager
def connect():
    """`with db.connect() as conn:` — one transaction: committed when the block ends, rolled back if it raises
    (the same behaviour as psycopg.connect(), but the connection goes back to the pool)."""
    pool = _get_pool()
    conn = None
    if pool is not None:
        from psycopg_pool import PoolTimeout
        try:
            conn = pool.getconn(timeout=POOL_WAIT)
        except PoolTimeout:
            conn = None                     # all busy (e.g. nested calls under load): never deadlock, open a direct one
    if conn is None:
        with _direct() as c:
            yield c
        return
    ok = False
    try:
        yield conn
        ok = True
    finally:
        try:
            if not conn.closed:
                conn.commit() if ok else conn.rollback()
        finally:
            pool.putconn(conn)


@contextmanager
def cursor(dict_rows=True):
    with connect() as conn:
        with conn.cursor(row_factory=dict_row if dict_rows else None) as cur:
            yield cur


log = logging.getLogger(__name__)


def init_db():
    with connect() as conn:
        conn.execute(SCHEMA_FILE.read_text())
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO zone_map (zone, scheme, report_group) VALUES (%s,%s,%s) "
                "ON CONFLICT (zone) DO NOTHING",
                DEFAULT_ZONES,
            )
        from .analysis import wasreb_map
        wasreb_map.seed(conn)
        # Uploads interrupted by a restart are re-queued.
        conn.execute(
            "UPDATE uploads SET status='queued', started_at=NULL WHERE status='processing'"
        )
    from . import tariff_store
    tariff_store.seed()
    from .perf import seed as perf_seed
    perf_seed.seed_if_empty()
    # Account details (used by bills, ledgers, statements and some reports) are rebuilt
    # from the listings whenever a listing loads. Data loaded before this table existed
    # (version 1) never filled it, so build it once here.
    empty = fetch_one("SELECT NOT EXISTS (SELECT 1 FROM account_dim) AS e")["e"]
    if empty and fetch_one("SELECT EXISTS (SELECT 1 FROM billing_listing) AS x")["x"]:
        from .ingest import loaders
        log.info("Building account details from the loaded billing listings…")
        loaders.refresh_account_dim()


def fetch_all(sql, params=None):
    with cursor() as cur:
        cur.execute(sql, params or {})
        return cur.fetchall()


def fetch_one(sql, params=None):
    with cursor() as cur:
        cur.execute(sql, params or {})
        return cur.fetchone()


def execute(sql, params=None) -> int:
    """Run a statement; returns the number of rows it touched."""
    with connect() as conn:
        return conn.execute(sql, params or {}).rowcount


def query_df(sql, params=None, work_mem: str | None = None) -> pd.DataFrame:
    """`work_mem` (e.g. "64MB") lets one heavy report sort and group in memory instead of on disk; SET LOCAL ends with the
    transaction, so the pooled connection goes back with the server default."""
    with cursor(dict_rows=False) as cur:
        if work_mem:
            cur.execute("SELECT set_config('work_mem', %s, true)", (work_mem,))
        cur.execute(sql, params or {})
        cols = [d.name for d in cur.description]
        return pd.DataFrame(cur.fetchall(), columns=cols)


def copy_df(conn, table: str, df: pd.DataFrame):
    """Bulk insert a DataFrame with COPY. NaN/NaT become NULL."""
    cols = list(df.columns)
    col_sql = ", ".join(f'"{c}"' for c in cols)
    obj = df.astype(object).where(pd.notna(df), None)
    with conn.cursor() as cur:
        with cur.copy(f"COPY {table} ({col_sql}) FROM STDIN") as cp:
            for row in obj.itertuples(index=False, name=None):
                cp.write_row(row)
