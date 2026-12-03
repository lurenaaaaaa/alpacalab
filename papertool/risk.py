from decimal import Decimal, InvalidOperation

PAPER = "https://paper-api.alpaca.markets"
DATA = "https://data.alpaca.markets"
STOCKS = ("AAPL", "MSFT", "SPY")


def order_fields(data, symbols, max_qty, max_notional):
    symbol, side = data.get("symbol"), data.get("side")
    if symbol not in symbols or side not in ("buy", "sell"):
        raise ValueError("代码或方向不允许")
    try:
        qty = Decimal(str(data.get("qty")))
        price = Decimal(str(data.get("limit_price")))
        if not qty.is_finite() or not price.is_finite():
            raise ValueError("数量与限价必须为有限数")
        if not (0 < qty <= max_qty and price > 0):
            raise ValueError("数量或限价超出范围")
        if qty.as_tuple().exponent < -9 or price.as_tuple().exponent < (-2 if price >= 1 else -4):
            raise ValueError("数量或限价的小数位过多")
        if price > max_notional / qty:
            raise ValueError("单笔名义金额超限")
    except InvalidOperation as error:
        raise ValueError("数量或限价格式错误") from error
    return dict(symbol=symbol, side=side, qty=str(qty), limit_price=str(price),
                type="limit", time_in_force="day"), str(qty * price)
