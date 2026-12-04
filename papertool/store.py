from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3


def now():
    return datetime.now(timezone.utc).isoformat()


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS account_snapshot (
                    time TEXT NOT NULL, equity TEXT, cash TEXT, buying_power TEXT,
                    market_value TEXT, error TEXT
                );
                CREATE TABLE IF NOT EXISTS order_audit (
                    time TEXT NOT NULL, action TEXT, symbol TEXT, side TEXT,
                    qty TEXT, limit_price TEXT, submitted INTEGER, order_id TEXT,
                    http_status INTEGER, error TEXT, reference TEXT
                );
                CREATE TABLE IF NOT EXISTS watchlist (symbol TEXT PRIMARY KEY, added_at TEXT);
                CREATE TABLE IF NOT EXISTS session (token TEXT PRIMARY KEY, expires INTEGER);
                CREATE TABLE IF NOT EXISTS preview (
                    id TEXT PRIMARY KEY, session TEXT, action TEXT, payload TEXT, expires INTEGER
                );
                CREATE TABLE IF NOT EXISTS auth_state (
                    id INTEGER PRIMARY KEY CHECK(id=1), last_step INTEGER, window INTEGER, failures INTEGER
                );
                INSERT OR IGNORE INTO auth_state VALUES (1,-1,0,0);
                CREATE TABLE IF NOT EXISTS strategy_state (name TEXT PRIMARY KEY, value TEXT);
                CREATE TABLE IF NOT EXISTS strategy_trade (
                    id TEXT PRIMARY KEY, time TEXT, symbol TEXT, side TEXT, qty TEXT,
                    price TEXT, notional TEXT, source TEXT
                );
                CREATE TABLE IF NOT EXISTS strategy_order (
                    client_id TEXT PRIMARY KEY, parent_id TEXT, time TEXT NOT NULL,
                    payload TEXT NOT NULL, order_id TEXT, status TEXT NOT NULL,
                    filled_qty TEXT, filled_notional TEXT, error TEXT
                );
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=20)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def execute(self, sql, params=()):
        with self.connect() as db:
            return db.execute(sql, params).rowcount

    def rows(self, sql, params=()):
        with self.connect() as db:
            return [dict(row) for row in db.execute(sql, params)]

    def audit(self, action, fields, status=200, error=None, submitted=False, order_id=None, reference=None):
        self.execute("INSERT INTO order_audit VALUES (?,?,?,?,?,?,?,?,?,?,?)", (
            now(), action, *(str(fields.get(k, ""))[:100] for k in
                             ("symbol", "side", "qty", "limit_price")),
            submitted, order_id, status, error, reference
        ))

    def preview(self, token, session, action, payload, expires):
        self.execute("INSERT INTO preview VALUES (?,?,?,?,?)",
                     (token, session, action, json.dumps(payload), expires))

    def consume(self, token, session, action, timestamp):
        with self.connect() as db:
            row = db.execute(
                "DELETE FROM preview WHERE id=? AND session=? AND action=? AND expires>? RETURNING payload",
                (token, session, action, timestamp),
            ).fetchone()
            if row is None:
                raise ValueError("预览无效、已使用或已过期")
            return json.loads(row["payload"])
