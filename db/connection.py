from contextlib import contextmanager
import os
import threading
import psycopg2
from psycopg2.extras import RealDictCursor
from psycopg2.pool import ThreadedConnectionPool
from dotenv import load_dotenv

load_dotenv()

_pool_lock = threading.Lock()
_pool = None
_pool_dsn = None


def _get_pool_size():
    min_conn = max(1, int(os.getenv("DB_POOL_MIN", "1")))
    max_conn = max(min_conn, int(os.getenv("DB_POOL_MAX", "10")))
    return min_conn, max_conn


def _get_pool():
    """Return a lazily initialized ThreadedConnectionPool for the current DATABASE_URL."""
    global _pool, _pool_dsn
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        raise RuntimeError("DATABASE_URL environment variable is not set.")

    with _pool_lock:
        if _pool is None or _pool_dsn != database_url:
            if _pool is not None:
                _pool.closeall()
            min_conn, max_conn = _get_pool_size()
            _pool = ThreadedConnectionPool(
                min_conn,
                max_conn,
                dsn=database_url,
                cursor_factory=RealDictCursor,
            )
            _pool_dsn = database_url
        return _pool


def close_db_pool():
    """Close all pooled database connections on shutdown."""
    global _pool, _pool_dsn
    with _pool_lock:
        if _pool is not None:
            _pool.closeall()
            _pool = None
            _pool_dsn = None


def get_db_connection():
    """Return a standalone PostgreSQL connection (caller is responsible for closing it)."""
    database_url = os.getenv("DATABASE_URL")
    return psycopg2.connect(database_url, cursor_factory=RealDictCursor)


@contextmanager
def db_cursor(commit=False):
    """Borrow a pooled connection, yield a RealDictCursor, commit/rollback, and return it."""
    pool = _get_pool()
    conn = pool.getconn()
    cur = conn.cursor()
    try:
        yield cur
        if commit:
            conn.commit()
    except Exception:
        if not conn.closed:
            conn.rollback()
        raise
    finally:
        cur.close()
        pool.putconn(conn, close=bool(conn.closed))
