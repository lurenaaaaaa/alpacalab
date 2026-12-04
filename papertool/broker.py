import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .risk import PAPER, DATA


class BrokerError(Exception):
    def __init__(self, status, message):
        self.status = status
        super().__init__(message)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Broker:
    def __init__(self, key, secret, paper=PAPER, data=DATA):
        if paper != PAPER or data != DATA:
            raise ValueError("ALPACA endpoint is outside the allowlist")
        self.key, self.secret = key, secret
        self.opener = build_opener(NoRedirect())

    def call(self, path, params=None, *, market=False, method="GET", body=None):
        url = (DATA if market else PAPER) + path
        if params:
            url += "?" + urlencode(params)
        request = Request(url, method=method, headers={
            "APCA-API-KEY-ID": self.key, "APCA-API-SECRET-KEY": self.secret,
            "Content-Type": "application/json",
        }, data=json.dumps(body).encode() if body is not None else None)
        try:
            with self.opener.open(request, timeout=12) as response:
                content = response.read()
                return response.status, json.loads(content) if content else None
        except HTTPError as error:
            detail = error.read(65536).decode("utf-8", errors="replace")
            for value in (self.key, self.secret):
                if value:
                    detail = detail.replace(value, "[REDACTED]")
            raise BrokerError(error.code, detail) from None
        except (OSError, URLError, ValueError):
            raise BrokerError(502, "Alpaca 请求失败或响应格式异常") from None

    def get(self, path, params=None, *, market=False):
        return self.call(path, params, market=market)[1]

    def submit_crypto_strategy_order(self, order):
        if (order["symbol"] not in ("BTC/USD", "ETH/USD")
                or order["type"] != "limit" or order["time_in_force"] != "ioc"):
            raise ValueError("策略只允许 BTC/USD 和 ETH/USD 的 IOC 限价单")
        return self.call("/v2/orders", method="POST", body=order)[1]

    def strategy_order(self, client_id):
        return self.get("/v2/orders:by_client_order_id", {"client_order_id": client_id})
