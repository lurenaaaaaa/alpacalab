import base64
from datetime import datetime, timezone
from decimal import Decimal
from tempfile import TemporaryDirectory
import time
import unittest

from papertool.app import Desk
from papertool.auth import Auth, totp
from papertool.broker import Broker, BrokerError
from papertool.risk import STOCKS, order_fields
from papertool.store import Store
from papertool.strategy import BTC, ETH, poll, signals

ORDER_ID = "01234567-89ab-cdef-0123-456789abcdef"
ORDER = dict(symbol="AAPL", side="buy", qty="1", limit_price="150")


class FakeBroker:
    key = "example-paper-id"

    def __init__(self):
        self.sent = []
        self.open = False
        self.fail = False

    def get(self, path, params=None, **kwargs):
        if path == "/v2/account":
            if self.fail:
                raise BrokerError(403, "denied")
            return dict(equity="10000", cash="9000", buying_power="9000", long_market_value="1000")
        if path == "/v2/orders":
            return [ORDER] if self.open else []
        if path == "/v2/orders/" + ORDER_ID:
            return {**ORDER, "status": "new", "id": ORDER_ID}
        raise AssertionError(path)

    def call(self, path, *, method, body=None):
        self.sent.append((path, method, body))
        return (200, {"id": ORDER_ID}) if method == "POST" else (204, None)


class DeskTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(temp.name + "/papertool.db")
        self.broker = FakeBroker()
        self.desk = Desk(self.broker, self.store)

    def test_live_and_redirect_addresses_rejected(self):
        for endpoint in ("https://api.alpaca.markets", "https://paper-api.alpaca.markets.evil.invalid"):
            with self.assertRaises(ValueError):
                Broker("example", "example", endpoint)

    def test_stock_scope_and_caps(self):
        for overrides in ({"symbol": "BTC/USD"}, {"qty": "1.01"}, {"limit_price": "1001"},
                          {"qty": "NaN"}, {"limit_price": "1.005"}):
            with self.assertRaises(ValueError):
                order_fields({**ORDER, **overrides}, STOCKS, Decimal(1), Decimal(1000))

    def test_preview_session_binding_audit_and_replay(self):
        preview = self.desk.write("/api/orders/preview", ORDER, "owner")
        self.assertEqual(self.broker.sent, [])
        request = {"confirm": True, "preview_id": preview["preview_id"], "qty": "10"}
        with self.assertRaises(ValueError):
            self.desk.write("/api/orders", request, "other")
        self.assertEqual(self.desk.write("/api/orders", request, "owner")["id"], ORDER_ID)
        self.assertEqual(self.broker.sent[0][2]["qty"], "1")
        with self.assertRaises(ValueError):
            self.desk.write("/api/orders", request, "owner")
        audit = self.store.rows("SELECT action, submitted FROM order_audit ORDER BY rowid")
        self.assertEqual(audit[0], {"action": "order_preview", "submitted": 0})
        self.assertEqual(len(self.broker.sent), 1)
        self.assertEqual(len(self.store.rows("SELECT * FROM account_snapshot")), 1)

    def test_open_order_recheck(self):
        preview = self.desk.write("/api/orders/preview", ORDER, "owner")
        self.broker.open = True
        with self.assertRaises(ValueError):
            self.desk.write("/api/orders", {"confirm": True, "preview_id": preview["preview_id"]}, "owner")
        self.assertEqual(self.broker.sent, [])

    def test_cancel_requires_matching_preview(self):
        path = "/api/orders/" + ORDER_ID + "/cancel"
        with self.assertRaises(ValueError):
            self.desk.write(path, {"confirm": True}, "owner")
        preview = self.desk.write(path + "/preview", {}, "owner")
        self.assertFalse(self.broker.sent)
        self.desk.write(path, {"confirm": True, "preview_id": preview["preview_id"]}, "owner")
        self.assertEqual(self.broker.sent[0][1], "DELETE")

    def test_failed_snapshot_survives_restart(self):
        self.broker.fail = True
        with self.assertRaises(BrokerError):
            self.desk.snapshot()
        self.assertEqual(self.desk.health()["equity"], "NOT COLLECTED")
        row = Store(self.store.path).rows("SELECT * FROM account_snapshot")[0]
        self.assertEqual(row["error"], "denied")
        self.assertIsNone(row["equity"])

    def test_history_routes_validate_dates_before_fetching(self):
        for path in ("/api/orders", "/api/fills", "/api/history"):
            for query in (
                {"from": ["2026-02-30"]},
                {"to": ["20261203"]},
                {"from": ["2026-12-04"], "to": ["2026-12-03"]},
            ):
                with self.subTest(path=path, query=query), self.assertRaises(ValueError):
                    self.desk.read(path, query)

    def test_history_date_filter_includes_both_utc_bounds(self):
        self.desk.snapshot()
        day = self.store.rows("SELECT time FROM account_snapshot")[0]["time"][:10]
        self.assertEqual(len(self.desk.read("/api/history", {"from": [day], "to": [day]})), 1)

    def test_totp_requires_password_and_prevents_replay(self):
        seed = b"12345678901234567890"
        auth = Auth(self.store, "student", "example-password-only", base64.b32encode(seed).decode())
        code = totp(seed, int(time.time()) // 30)
        self.assertEqual(totp(seed, 1), "287082")
        data = {"username": "student", "password": "wrong", "totp": code}
        self.assertIsNone(auth.login(data))
        data["password"] = "example-password-only"
        self.assertTrue(auth.login(data))
        self.assertIsNone(auth.login(data))

    def test_strategy_strict_thresholds(self):
        self.assertEqual(signals(Decimal(100), Decimal(100), Decimal("99.75")), [])
        self.assertEqual(signals(Decimal(100), Decimal(101), Decimal(101)), [])
        self.assertEqual(signals(Decimal(100), Decimal(100), Decimal("99.74")), ["buy"])
        self.assertEqual(signals(Decimal(100), Decimal(102), Decimal("101.01")), ["sell", "buy"])

    def test_btc_and_eth_recorded_together_once_per_hour(self):
        timestamp = datetime.now(timezone.utc).isoformat()
        hour = datetime.fromisoformat(timestamp).replace(minute=0, second=0, microsecond=0).isoformat()
        class Market:
            def get(self, path, params=None, *, market=False):
                assert market
                if path.endswith("/bars"):
                    return {"bars": {BTC: [{"t": hour, "o": 100, "h": 101}]}}
                return {"trades": {BTC: {"t": timestamp, "p": 100}, ETH: {"t": timestamp, "p": 1000}}}
        poll(Market(), self.store)
        poll(Market(), self.store)
        rows = self.store.rows("SELECT symbol,side,notional FROM strategy_trade ORDER BY rowid")
        self.assertEqual([(r["symbol"], r["side"]) for r in rows], [(BTC,"buy"), (ETH,"sell")])
        self.assertTrue(all(r["notional"] == "1000" for r in rows))
