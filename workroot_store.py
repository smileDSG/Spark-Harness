"""Per-user selected Agent work roots."""

from pathlib import Path
import sqlite3

import config

PROJECT_DIR = Path(__file__).parent.resolve()
DB_FILE = (PROJECT_DIR / config.DB_PATH).resolve()


def _connect():
    DB_FILE.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_FILE), timeout=5)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS user_work_roots ("
        "owner TEXT PRIMARY KEY, path TEXT NOT NULL)"
    )
    return conn


def get(owner: str) -> str | None:
    if not owner:
        return None
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT path FROM user_work_roots WHERE owner=?", (owner,)
        ).fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def set(owner: str, path: str) -> None:
    if not owner:
        raise ValueError("工作目录必须关联到已登录用户")
    conn = _connect()
    try:
        with conn:
            conn.execute(
                "INSERT INTO user_work_roots(owner, path) VALUES (?, ?) "
                "ON CONFLICT(owner) DO UPDATE SET path=excluded.path",
                (owner, path),
            )
    finally:
        conn.close()


def clear(owner: str) -> None:
    if not owner:
        return
    conn = _connect()
    try:
        with conn:
            conn.execute("DELETE FROM user_work_roots WHERE owner=?", (owner,))
    finally:
        conn.close()
