from datetime import datetime, timezone, timedelta
from decimal import Decimal
import json

from .store import now

BTC, ETH = "BTC/USD", "ETH/USD"


def signals(open_price, high, price):
    sell = price > open_price * Decimal("1.01")
    buy = price < high * Decimal("0.9975")
    return [side for side, active in (("sell", sell), ("buy", buy)) if active]


def fresh_market_time(sample, label, current, hour=None):
    if not sample or not sample.get("t"):
        raise ValueError(f"{label}缺少时间戳")
    tick = datetime.fromisoformat(sample["t"].replace("Z", "+00:00"))
    age = (current - tick).total_seconds()
    if age > 90 or age < -30 or (hour is not None and tick < hour):
        raise ValueError(f"{label}不在有效时间范围 · {tick.isoformat()} · 距当前 {age:.0f} 秒")
    return tick


def market_sample(broker, *, include_eth=True):
    timestamp = datetime.now(timezone.utc)
    hour = timestamp.replace(minute=0, second=0, microsecond=0)
    path = "/v1beta3/crypto/us"
    response = broker.get(path + "/bars", {
        "symbols": BTC, "timeframe": "1Min", "start": hour.isoformat(), "limit": 120,
    }, market=True)
    bars = (response.get("bars") or {}).get(BTC) or []
    symbols = (BTC, ETH) if include_eth else (BTC,)
    trades = broker.get(path + "/latest/trades", {"symbols": ",".join(symbols)}, market=True).get("trades") or {}
    current = datetime.now(timezone.utc)
    if current.replace(minute=0, second=0, microsecond=0) != hour:
        raise ValueError("跨整点采样，等待下一轮 BTC 行情")
    prices = {}
    for symbol in symbols:
        trade = trades.get(symbol)
        fresh_market_time(trade, f"{symbol} 最新成交", current, hour)
        prices[symbol] = Decimal(str(trade["p"]))
    if not bars or datetime.fromisoformat(bars[0]["t"].replace("Z", "+00:00")) != hour:
        raise ValueError(f"BTC/USD 缺少 {hour.isoformat()} 的开盘分钟行情")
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
