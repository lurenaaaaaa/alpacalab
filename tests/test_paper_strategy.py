from datetime import datetime, timedelta, timezone
from decimal import Decimal
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from papertool.broker import BrokerError
from papertool.paper_strategy import order_history, poll_paper
from papertool.store import Store
from papertool.strategy import BTC, ETH, market_sample


class CryptoMarketTests(unittest.TestCase):
    def test_paper_signal_can_read_btc_without_an_eth_trade(self):
        current = datetime(2026, 12, 4, 8, 26, 52, tzinfo=timezone.utc)
        hour = current.replace(minute=0, second=0)

        class Market:
            def get(self, path, params, *, market):
                if path.endswith("/bars"):
                    return {"bars": {BTC: [{"t": hour.isoformat(), "o": 100, "h": 101}]}}
                return {"trades": {BTC: {"t": self.tick.isoformat(), "p": 100}}}

        broker = Market()
        broker.tick = current
        with patch("papertool.strategy.datetime", wraps=datetime) as clock:
            clock.now.return_value = current
            self.assertEqual(market_sample(broker, include_eth=False)[3], {BTC: Decimal(100)})
            with self.assertRaisesRegex(ValueError, "ETH/USD 最新成交缺少时间戳"):
                market_sample(broker)
            broker.tick = current - timedelta(seconds=91)
            with self.assertRaisesRegex(ValueError, "BTC/USD 最新成交.*91 秒"):
                market_sample(broker, include_eth=False)


class FakePaper:
    def __init__(self):
        self.sent = []
        self.orders = {}
        self.eth_qty = "5"
        self.timeout = False
        self.reject = False

    def get(self, path, params=None):
        if path == "/v2/assets":
            return [dict(symbol=symbol, tradable=True, price_increment="0.01",
                         min_order_size="0.0001", min_trade_increment="0.0001")
                    for symbol in (BTC, ETH)]
        if path == "/v2/positions":
            return [dict(symbol="ETHUSD", qty_available=self.eth_qty, asset_class="crypto")]
        if path == "/v2/account":
            return {"non_marginable_buying_power": "5000"}
        raise AssertionError(path)

    def submit_crypto_strategy_order(self, order):
        self.sent.append(order)
        if self.reject:
            raise BrokerError(403, "order rejected")
        ident = order["client_order_id"]
        is_btc = order["symbol"] == BTC
        self.orders[ident] = dict(id=ident + "-broker", status="partially_filled" if is_btc else "filled",
                                  filled_qty="0.005" if is_btc else order["qty"],
                                  filled_avg_price="99000" if is_btc else "1000")
        if self.timeout:
            raise BrokerError(502, "submission response lost")
        return self.orders[ident]

    def strategy_order(self, ident):
        return self.orders[ident]


class PaperStrategyTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(temp.name + "/papertool.db")
        self.broker = FakePaper()
        hour = datetime(2026, 12, 4, tzinfo=timezone.utc)
        sample = (hour, Decimal(99500), Decimal(100000), {BTC: Decimal(99000), ETH: Decimal(1000)})
        mock = patch("papertool.paper_strategy.market_sample", return_value=sample)
        mock.start()
        self.addCleanup(mock.stop)
        quote = patch("papertool.paper_strategy.hedge_price", return_value=Decimal(1000))
        quote.start()
        self.addCleanup(quote.stop)

    def poll(self):
        poll_paper(self.broker, self.store)

    def test_ioc_partial_fill_hedged_once_after_cancellation(self):
        self.poll()
        self.poll()
        self.assertEqual([order["symbol"] for order in self.broker.sent], [BTC])
        btc = self.broker.sent[0]
        self.assertLessEqual(Decimal(btc["qty"]) * Decimal(btc["limit_price"]), 1000)
        self.broker.orders[btc["client_order_id"]]["status"] = "canceled"
        self.poll()
        self.poll()
        self.assertEqual([(o["symbol"], o["side"]) for o in self.broker.sent], [(BTC, "buy"), (ETH, "sell")])
        self.assertEqual(Decimal(self.broker.sent[1]["qty"]), Decimal("0.495"))
        self.assertEqual(Decimal(order_history(self.store)[1]["unhedged"]), 0)

    def test_recovers_lost_submit_response_without_duplicate(self):
        self.broker.timeout = True
        self.poll()
        self.assertEqual(order_history(self.store)[0]["status"], "submitting")
        self.store = Store(self.store.path)
        self.poll()
        self.assertEqual(order_history(self.store)[0]["status"], "partially_filled")
        self.assertEqual(len(self.broker.sent), 1)

    def test_btc_rejection_does_not_submit_eth(self):
        self.broker.reject = True
        self.poll()
        self.poll()
        self.assertEqual(len(self.broker.sent), 1)
        self.assertEqual(order_history(self.store)[0]["status"], "rejected")

    def test_btc_buy_blocked_without_sellable_eth(self):
        self.broker.eth_qty = "0"
        with self.assertRaisesRegex(ValueError, "ETH/USD"):
            self.poll()
        self.assertEqual(self.broker.sent, [])

    def test_unsellable_hedge_reports_uncovered_btc_amount(self):
        self.poll()
        btc = self.broker.sent[0]
        self.broker.orders[btc["client_order_id"]]["status"] = "canceled"
        self.broker.eth_qty = "0"
        with self.assertRaisesRegex(ValueError, "ETH/USD"):
            self.poll()
        row = order_history(self.store)[0]
        self.assertEqual(Decimal(row["unhedged"]), 495)
        self.assertIn("ETH/USD", row["error"])
        self.assertEqual(len(self.broker.sent), 1)
