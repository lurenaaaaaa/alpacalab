from datetime import datetime, timezone
from decimal import Decimal, ROUND_DOWN
import json

from .broker import BrokerError
from .store import now
from .strategy import BTC, ETH, fresh_market_time, market_sample, signals

TERMINAL = ("filled", "canceled", "expired", "rejected")


def round_down(value, increment):
    return (value / increment).to_integral_value(rounding=ROUND_DOWN) * increment


def ticket(asset, symbol, side, price, *, amount=None, qty=None):
    if not asset.get("tradable"):
        raise ValueError(f"{symbol} 不可交易")
    limit = round_down(price, Decimal(asset["price_increment"]))
    if limit <= 0:
        raise ValueError(f"{symbol} 限价无效")
    quantity = round_down(amount / limit if qty is None else qty, Decimal(asset["min_trade_increment"]))
    if quantity < Decimal(asset["min_order_size"]):
        raise ValueError(f"{symbol} 数量低于最小下单量")
    return {"symbol": symbol, "side": side, "qty": format(quantity, "f"),
            "limit_price": format(limit, "f"), "type": "limit", "time_in_force": "ioc"}


def save_order(store, ident, parent, payload):
    store.execute("INSERT OR IGNORE INTO strategy_order VALUES (?,?,?,?,NULL,'prepared',NULL,NULL,NULL)",
                  (ident, parent, now(), json.dumps({**payload, "client_order_id": ident})))


def record_result(store, ident, result):
    qty = Decimal(result.get("filled_qty") or "0")
    notional = qty * Decimal(result.get("filled_avg_price") or "0")
    store.execute("""UPDATE strategy_order SET order_id=?, status=?, filled_qty=?,
                     filled_notional=?, error=NULL WHERE client_id=?""",
                  (result["id"], result["status"], str(qty), str(notional), ident))


def reconcile(broker, store):
    rows = store.rows("SELECT * FROM strategy_order ORDER BY time")
    for row in rows:
        ident = row["client_id"]
        if row["status"] in TERMINAL:
            continue
        try:
            if row["status"] == "prepared":
                claimed = store.execute(
                    "UPDATE strategy_order SET status='submitting' WHERE client_id=? AND status='prepared'",
                    (ident,),
                )
                if not claimed:
                    continue
                try:
                    result = broker.submit_crypto_strategy_order(json.loads(row["payload"]))
                except BrokerError as error:
                    # A duplicate ID, connectivity error, or upstream failure requires reconciliation.
                    duplicate = "client_order_id" in str(error).lower()
                    status = "rejected" if error.status in (400, 401, 403, 422) and not duplicate else "submitting"
                    store.execute("UPDATE strategy_order SET status=?, error=? WHERE client_id=?",
                                  (status, str(error), ident))
                    continue
            else:
                result = broker.strategy_order(ident)
            record_result(store, ident, result)
        except BrokerError as error:
            store.execute("UPDATE strategy_order SET error=? WHERE client_id=?", (str(error), ident))


def available_positions(broker):
    return {
        row["symbol"].replace("/", ""): max(Decimal(0), Decimal(row.get("qty_available") or "0"))
        for row in broker.get("/v2/positions")
        if row.get("asset_class") == "crypto"
    }


def hedge_price(broker, side):
    response = broker.get("/v1beta3/crypto/us/latest/quotes", {"symbols": ETH}, market=True)
    quote = (response.get("quotes") or {}).get(ETH)
    fresh_market_time(quote, "ETH/USD 对冲报价", datetime.now(timezone.utc))
    price = Decimal(str(quote.get("bp" if side == "sell" else "ap") or "0"))
    if not price.is_finite() or price <= 0:
        raise ValueError("ETH/USD 对冲报价无效")
    return price


def poll_paper(broker, store):
    # Reconcile after a restart even when the market data feed is unavailable.
    reconcile(broker, store)
    orders = store.rows("SELECT * FROM strategy_order ORDER BY time")
    by_id = {row["client_id"]: row for row in orders}
    pending_hedge = next((row for row in orders if row["parent_id"] is None
                          and row["status"] in TERMINAL and Decimal(row["filled_notional"] or "0") > 0
                          and row["client_id"] + "-eth" not in by_id), None)
    active = any(row["status"] not in TERMINAL for row in orders)
    candidates = []
    if not active and not pending_hedge:
        hour, opened, peak, prices = market_sample(broker, include_eth=False)
        candidates = [(f"pt-{hour:%Y%m%d%H}-{side}", side) for side in signals(opened, peak, prices[BTC])
                      if f"pt-{hour:%Y%m%d%H}-{side}" not in by_id]

    if not active and (pending_hedge or candidates):
        assets = {row["symbol"]: row for row in broker.get("/v2/assets", {"asset_class": "crypto"})}
        holdings = available_positions(broker)
        buying_power = Decimal(broker.get("/v2/account")["non_marginable_buying_power"])
        if pending_hedge:
            parent = pending_hedge["client_id"]
            btc_side = json.loads(pending_hedge["payload"])["side"]
            side = "sell" if btc_side == "buy" else "buy"
            amount = Decimal(pending_hedge["filled_notional"])
            try:
                order = ticket(assets[ETH], ETH, side, hedge_price(broker, side), amount=amount)
                check_funds(order, holdings, buying_power)
            except ValueError as error:
                store.execute("UPDATE strategy_order SET error=? WHERE client_id=?", (str(error), parent))
                raise
            store.execute("UPDATE strategy_order SET error=NULL WHERE client_id=?", (parent,))
            save_order(store, parent + "-eth", parent, order)
        else:
            errors = []
            for ident, side in candidates:
                try:
                    if side == "buy":
                        order = ticket(assets[BTC], BTC, side, prices[BTC], amount=Decimal(1000))
                        check_funds(ticket(assets[ETH], ETH, "sell", hedge_price(broker, "sell"),
                                           amount=Decimal(1000)),
                                    holdings, buying_power)
                    else:
                        order = ticket(assets[BTC], BTC, side, prices[BTC],
                                       qty=holdings.get("BTCUSD", Decimal(0)) / 2)
                    check_funds(order, holdings, buying_power)
                except ValueError as error:
                    errors.append(str(error))
                    continue
                save_order(store, ident, None, order)
                break
            else:
                raise ValueError("；".join(errors))
        reconcile(broker, store)
    store.execute("INSERT OR REPLACE INTO strategy_state VALUES ('status',?)",
                  (json.dumps({"time": now(), "error": None}),))


def check_funds(order, holdings, buying_power):
    qty = Decimal(order["qty"])
    if order["side"] == "sell" and qty > holdings.get(order["symbol"].replace("/", ""), Decimal(0)):
        raise ValueError(f'{order["symbol"]} 可卖持仓不足')
    if order["side"] == "buy" and qty * Decimal(order["limit_price"]) > buying_power:
        raise ValueError(f'{order["symbol"]} 可用购买力不足')


def order_history(store):
    rows = store.rows("SELECT * FROM strategy_order ORDER BY rowid DESC")
    by_parent = {row["parent_id"]: row for row in rows if row["parent_id"]}
    result = []
    for row in rows[:100]:
        payload = json.loads(row.pop("payload"))
        remaining = None
        if row["parent_id"] is None and row["filled_notional"] is not None:
            hedge = by_parent.get(row["client_id"], {})
            remaining = str(max(Decimal(0), Decimal(row["filled_notional"])
                                - Decimal(hedge.get("filled_notional") or "0")))
        result.append({**row, "symbol": payload["symbol"], "side": payload["side"], "unhedged": remaining})
    return result
