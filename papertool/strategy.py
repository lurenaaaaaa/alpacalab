from datetime import datetime, timezone, timedelta
from decimal import Decimal
import json

from .store import now

BTC, ETH = "BTC/USD", "ETH/USD"


def signals(open_price, high, price):
    sell = price > open_price * Decimal("1.01")
    buy = price < high * Decimal("0.9975")
    return [side for side, active in (("sell", sell), ("buy", buy)) if active]


def market_sample(broker):
    timestamp = datetime.now(timezone.utc)
    hour = timestamp.replace(minute=0, second=0, microsecond=0)
    path = "/v1beta3/crypto/us"
    response = broker.get(path + "/bars", {
        "symbols": BTC, "timeframe": "1Min", "start": hour.isoformat(), "limit": 120,
    }, market=True)
    bars = (response.get("bars") or {}).get(BTC) or []
    trades = broker.get(path + "/latest/trades", {"symbols": f"{BTC},{ETH}"}, market=True)["trades"]
    for symbol in (BTC, ETH):
        tick = datetime.fromisoformat(trades[symbol]["t"].replace("Z", "+00:00"))
        if not max(hour, timestamp - timedelta(seconds=90)) <= tick <= timestamp + timedelta(seconds=30):
            raise ValueError("行情过期或本小时样本不足")
    prices = {symbol: Decimal(str(trades[symbol]["p"])) for symbol in (BTC, ETH)}
    if not bars or datetime.fromisoformat(bars[0]["t"].replace("Z", "+00:00")) != hour:
        raise ValueError("缺少整点开盘分钟行情")
    opened = Decimal(str(bars[0]["o"]))
    peak = max(prices[BTC], *(Decimal(str(bar["h"])) for bar in bars))
    if opened <= 0 or min(prices.values()) <= 0:
        raise ValueError("行情价格无效")
    return hour, opened, peak, prices


def poll(broker, store):
    hour, opened, peak, prices = market_sample(broker)
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT value FROM strategy_state WHERE name='portfolio'").fetchone()
        if row:
            portfolio = {key: Decimal(value) for key, value in json.loads(row[0]).items()}
        else:
            portfolio = {"cash": Decimal(50000), BTC: Decimal(0), ETH: Decimal(5)}
        for side in signals(opened, peak, prices[BTC]):
            signal = f"{hour.isoformat()}:{side}"
            if db.execute("SELECT 1 FROM strategy_trade WHERE id=?", (signal,)).fetchone():
                continue
            amount = Decimal(1000) if side == "buy" else portfolio[BTC] * prices[BTC] / 2
            if amount <= 0 or (side == "buy" and (portfolio["cash"] < amount or portfolio[ETH] * prices[ETH] < amount)):
                continue
            for ident, symbol, direction, source in (
                (signal, BTC, side, "BTC 小时信号"),
                (signal + ":hedge", ETH, "sell" if side == "buy" else "buy", "ETH 反向成交"),
            ):
                qty = amount / prices[symbol]
                portfolio[symbol] += qty if direction == "buy" else -qty
                portfolio["cash"] += -amount if direction == "buy" else amount
                db.execute("INSERT INTO strategy_trade VALUES (?,?,?,?,?,?,?,?)",
                           (ident, now(), symbol, direction, str(qty), str(prices[symbol]), str(amount), source))
        for name, value in (
            ("portfolio", {key: str(value) for key, value in portfolio.items()}),
            ("market", {"time": now(), "open": str(opened), "high": str(peak),
                        "btc": str(prices[BTC]), "eth": str(prices[ETH])}),
            ("status", {"time": now(), "error": None}),
        ):
            db.execute("INSERT OR REPLACE INTO strategy_state VALUES (?,?)", (name, json.dumps(value)))
