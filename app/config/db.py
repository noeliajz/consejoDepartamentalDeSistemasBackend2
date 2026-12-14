import os
import time
from urllib.parse import urlparse
import mysql.connector
from mysql.connector import pooling
from dotenv import load_dotenv

load_dotenv()


def _db_config():
    mysql_url = (os.getenv("MYSQL_URL") or os.getenv("DATABASE_URL") or "").strip()
    if mysql_url.startswith("mysql"):
        parsed = urlparse(mysql_url)
        return {
            "host": parsed.hostname or "localhost",
            "port": int(parsed.port or 3306),
            "user": parsed.username or "root",
            "password": parsed.password or "",
            "database": (parsed.path or "").lstrip("/") or "consejo_departamental",
        }
    return {
        "host": os.getenv("DB_HOST") or os.getenv("MYSQLHOST") or "localhost",
        "port": int(os.getenv("DB_PORT") or os.getenv("MYSQLPORT") or 3306),
        "user": os.getenv("DB_USER") or os.getenv("MYSQLUSER") or "root",
        "password": os.getenv("DB_PASSWORD") if os.getenv("DB_PASSWORD") is not None else (os.getenv("MYSQLPASSWORD") or ""),
        "database": os.getenv("DB_NAME") or os.getenv("MYSQLDATABASE") or "consejo_departamental",
    }


_pool_size = max(10, min(32, int(os.getenv("DB_POOL_SIZE", "20"))))
pool = pooling.MySQLConnectionPool(
    pool_name="consejo_pool",
    pool_size=_pool_size,
    **_db_config(),
)


def get_db():
    """Devuelve una conexión individual desde el pool, con reintento ante picos de concurrencia."""
    last_err = None
    for _ in range(10):
        try:
            conn = pool.get_connection()
            try:
                conn.ping(reconnect=True, attempts=2, delay=1)
            except Exception:
                pass
            return conn
        except pooling.PoolError as err:
            last_err = err
            time.sleep(0.05)
    raise last_err

def query(sql, params=None, one=False):
    """SELECT: devuelve lista de dicts (o un dict si one=True)."""
    conn = get_db()
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute(sql, params or ())
        rows = cur.fetchall()
        if one:
            return rows[0] if rows else None
        return rows
    finally:
        conn.close()

def execute(sql, params=None):
    """INSERT/UPDATE/DELETE: devuelve el id insertado."""
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute(sql, params or ())
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()

if __name__ == "__main__":
    print(query("SELECT COUNT(*) AS total FROM consejero"))