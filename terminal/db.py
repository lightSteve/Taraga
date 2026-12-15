"""SQLite 저장소. 별도 DB 서버 없이 파일 하나로 동작한다."""

import json
import os
import sqlite3
import threading
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('admin', 'member')),
    disabled INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at REAL NOT NULL,
    last_seen REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS invites (
    token_hash TEXT PRIMARY KEY,
    created_by INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at REAL NOT NULL,
    used_at REAL
);
CREATE TABLE IF NOT EXISTS login_failures (key TEXT NOT NULL, at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS ix_failures ON login_failures(key, at);
CREATE TABLE IF NOT EXISTS watchlist (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    code TEXT NOT NULL,
    added_at REAL NOT NULL,
    PRIMARY KEY (user_id, code)
);
CREATE TABLE IF NOT EXISTS stock_daily (
    code TEXT NOT NULL, d TEXT NOT NULL,
    o REAL, h REAL, l REAL, c REAL NOT NULL, vol REAL, val REAL,
    f REAL, i REAL, p REAL, pension REAL,
    PRIMARY KEY (code, d)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS market_daily (
    market TEXT NOT NULL, d TEXT NOT NULL, c REAL NOT NULL,
    f REAL, i REAL, p REAL,
    PRIMARY KEY (market, d)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS market_intraday (
    market TEXT NOT NULL, d TEXT NOT NULL, t TEXT NOT NULL, c REAL NOT NULL,
    f REAL, i REAL, p REAL,
    PRIMARY KEY (market, d, t)
) WITHOUT ROWID;
"""

STOCK_COLS = ("code", "d", "o", "h", "l", "c", "vol", "val", "f", "i", "p", "pension")
MARKET_COLS = ("market", "d", "c", "f", "i", "p")
INTRADAY_COLS = ("market", "d", "t", "c", "f", "i", "p")


class Database:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(path.parent, 0o700)
        path.touch(mode=0o600, exist_ok=True)
        os.chmod(path, 0o600)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.executescript(SCHEMA)

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        """여러 문장을 한 트랜잭션으로 묶는다. 예외가 나면 되돌린다."""
        with self._lock, self._conn:
            yield self._conn

    def rows(self, sql: str, args: Iterable[Any] = ()) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql, tuple(args)).fetchall()]

    def one(self, sql: str, args: Iterable[Any] = ()) -> dict[str, Any] | None:
        found = self.rows(sql, args)
        return found[0] if found else None

    def run(self, sql: str, args: Iterable[Any] = ()) -> int:
        with self.tx() as conn:
            return conn.execute(sql, tuple(args)).rowcount

    def _upsert(self, table: str, cols: tuple[str, ...], rows: list[dict[str, Any]]) -> None:
        marks = ",".join("?" * len(cols))
        sql = f"INSERT OR REPLACE INTO {table} ({','.join(cols)}) VALUES ({marks})"  # noqa: S608 - 상수만 사용
        with self.tx() as conn:
            conn.executemany(sql, [tuple(r.get(c) for c in cols) for r in rows])

    def save_stock_daily(self, code: str, rows: list[dict[str, Any]]) -> None:
        self._upsert("stock_daily", STOCK_COLS, [{**r, "code": code} for r in rows])

    def save_market_daily(self, market: str, rows: list[dict[str, Any]]) -> None:
        self._upsert("market_daily", MARKET_COLS, [{**r, "market": market} for r in rows])

    def save_intraday(self, row: dict[str, Any]) -> None:
        self._upsert("market_intraday", INTRADAY_COLS, [row])

    def get_json(self, key: str) -> Any:
        row = self.one("SELECT value FROM kv WHERE key=?", (key,))
        return json.loads(row["value"]) if row else None

    def json_prefix(self, prefix: str) -> dict[str, Any]:
        """prefix로 시작하는 키의 값을, prefix를 뗀 이름으로 돌려준다."""
        found = self.rows("SELECT key, value FROM kv WHERE substr(key, 1, ?)=?", (len(prefix), prefix))
        return {r["key"][len(prefix):]: json.loads(r["value"]) for r in found}

    def put_json(self, key: str, value: Any) -> None:
        self.run("INSERT OR REPLACE INTO kv VALUES (?,?)", (key, json.dumps(value, ensure_ascii=False, allow_nan=False)))

    def close(self) -> None:
        with self._lock:
            self._conn.close()
