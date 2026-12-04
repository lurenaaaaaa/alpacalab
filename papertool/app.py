from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from http.cookies import SimpleCookie, CookieError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
from threading import Lock, Thread
import time
from urllib.parse import parse_qs, urlsplit

from .auth import Auth, digest
from .broker import Broker, BrokerError
from .risk import DATA, PAPER, STOCKS, order_fields
from .store import Store, now
from .strategy import poll
from .paper_strategy import order_history, poll_paper

STATIC = Path(__file__).with_name("static")


class Desk:
    def __init__(self, broker, store, symbols=STOCKS, qty=Decimal(1), notional=Decimal(1000)):
        self.broker, self.store, self.symbols = broker, store, symbols
        self.qty, self.notional = qty, notional
        self.trade_lock = Lock()

    def snapshot(self):
        try:
            data = self.broker.get("/v2/account")
            values = tuple(data[k] for k in ("equity", "cash", "buying_power", "long_market_value"))
        except (BrokerError, KeyError) as error:
            self.store.execute("INSERT INTO account_snapshot VALUES (?,NULL,NULL,NULL,NULL,?)",
                               (now(), str(error)))
            raise
        self.store.execute("INSERT INTO account_snapshot VALUES (?,?,?,?,?,NULL)", (now(), *values))
        return data

    def health(self):
        status = {"paper": True, "key_suffix": self.broker.key[-4:] if len(self.broker.key) > 4 else "—",
                  "connected": False, "equity": "NOT COLLECTED"}
        try:
            account = self.broker.get("/v2/account")
            status.update(connected=True, equity=account.get("equity", "NOT COLLECTED"))
        except BrokerError as error:
            status.update(http_status=error.status, error=str(error))
        return status

    def available(self, order):
        orders = self.broker.get("/v2/orders", {"status": "open", "symbols": order["symbol"], "limit": 1})
        if orders:
            raise ValueError("该代码已有未完成订单")

    def read(self, path, query):
        value = lambda key: query.get(key, [""])[0]
        if path in ("/api/orders", "/api/fills", "/api/history"):
            start, end = value("from"), value("to")
            for bound in (start, end):
                if bound:
                    try:
                        if date.fromisoformat(bound).isoformat() != bound:
                            raise ValueError()
                    except ValueError:
                        raise ValueError("日期必须为有效的 YYYY-MM-DD 格式（UTC）") from None
            if start and end and start > end:
                raise ValueError("起始日期不能晚于结束日期（UTC）")

        def filtered(rows, timestamp):
            return [row for row in rows
                    if all(not value(k) or row.get(k) == value(k) for k in ("symbol", "side", "status"))
                    and (not value("from") or row[timestamp][:10] >= value("from"))
                    and (not value("to") or row[timestamp][:10] <= value("to"))]

        if path == "/api/account":
            return self.snapshot()
        if path == "/api/overview":
            return self.broker.get("/v2/account")
        if path == "/api/positions":
            return self.broker.get("/v2/positions")
        if path == "/api/orders":
            status = value("status") or "open"
            if status not in ("open", "closed"):
                raise ValueError("委托类别无效")
            params = {"status": status, "limit": 500, "direction": "desc"}
            if value("symbol"):
                params["symbols"] = value("symbol")
            if value("side"):
                params["side"] = value("side")
            if value("from"):
                params["after"] = value("from") + "T00:00:00Z"
            if value("to"):
                params["until"] = value("to") + "T23:59:59.999999Z"
            rows = self.broker.get("/v2/orders", params)
            return [row for row in rows if not value("state") or row.get("status") == value("state")]
        if path == "/api/fills":
            params = {"activity_types": "FILL", "page_size": 100}
            if value("from"):
                params["after"] = value("from") + "T00:00:00Z"
            if value("to"):
                params["until"] = value("to") + "T23:59:59.999999Z"
            rows = []
            while True:
                page = self.broker.get("/v2/account/activities", params)
                rows.extend(page)
                if len(page) < 100 or params.get("page_token") == page[-1]["id"]:
                    break
                params["page_token"] = page[-1]["id"]
            return filtered(rows, "transaction_time")
        if path == "/api/history":
            return filtered(self.store.rows("SELECT * FROM account_snapshot ORDER BY time DESC"), "time")
        if path == "/api/audit":
            return self.store.rows("SELECT * FROM order_audit ORDER BY rowid DESC LIMIT 500")
        if path == "/api/watchlist":
            return self.store.rows("SELECT * FROM watchlist ORDER BY added_at")
        if path == "/api/config":
            return {"symbols": self.symbols}
        if path == "/api/strategies":
            return {"mode": getattr(self, "strategy_mode", "simulation"),
                    "orders": order_history(self.store),
                    "state": {row["name"]: json.loads(row["value"]) for row in
                              self.store.rows("SELECT * FROM strategy_state")},
                    "trades": self.store.rows("SELECT * FROM strategy_trade ORDER BY rowid DESC LIMIT 100")}
        match = re.fullmatch(r"/api/(quotes|bars)/([A-Z]+)", path)
        if match:
            kind, symbol = match.groups()
            if symbol not in self.symbols:
                raise ValueError("代码不允许")
            endpoint = f"/v2/stocks/{symbol}"
            if kind == "quotes":
                return self.broker.get(endpoint + "/snapshot", {"feed": "iex"}, market=True)
            start = (datetime.now(timezone.utc) - timedelta(days=65)).date().isoformat()
            result = self.broker.get(endpoint + "/bars", {
                "timeframe": "1Day", "start": start, "sort": "desc", "limit": 30, "feed": "iex"
            }, market=True)
            return list(reversed(result.get("bars") or []))
        raise BrokerError(404, "接口不存在")

    def write(self, path, body, session):
        if path == "/api/watchlist":
            symbol = body.get("symbol")
            if symbol not in self.symbols:
                raise ValueError("代码不允许")
            if body.get("remove") is True:
                self.store.execute("DELETE FROM watchlist WHERE symbol=?", (symbol,))
            else:
                self.store.execute("INSERT OR IGNORE INTO watchlist VALUES (?,?)", (symbol, now()))
            return {"ok": True}

        match = re.fullmatch(r"/api/orders/([a-fA-F0-9-]{36})/cancel(/preview)?", path)
        is_order = path in ("/api/orders", "/api/orders/preview")
        if not (match or is_order):
            raise BrokerError(404, "接口不存在")
        action = "order" if is_order else "cancel"
        preview = path.endswith("/preview")
        order_id = match[1] if match else None
        fields, reference, submitted = body, None, False
        event = action + ("_preview" if preview else "_submit")
        try:
            with self.trade_lock:
                if preview:
                    if is_order:
                        fields, notional = order_fields(body, self.symbols, self.qty, self.notional)
                        self.available(fields)
                        payload = fields
                    else:
                        fields = self.broker.get(f"/v2/orders/{order_id}")
                        if fields.get("symbol") not in self.symbols or fields.get("status") in (
                            "filled", "canceled", "expired", "rejected", "replaced", "pending_cancel"
                        ):
                            raise ValueError("此订单不可撤销")
                        payload, notional = {"id": order_id, "fields": fields}, None
                    reference = secrets.token_urlsafe(20)
                    self.store.preview(reference, session, action, payload, int(time.time()) + 120)
                    self.store.audit(event, fields, order_id=order_id, reference=reference)
                    return {"preview_id": reference, "order": fields, "notional": notional, "expires_in": 120}
                reference = body.get("preview_id")
                if body.get("confirm") is not True or not isinstance(reference, str):
                    raise ValueError("请先预览，再确认提交")
                payload = self.store.consume(reference, session, action, int(time.time()))
                if is_order:
                    fields = payload
                    self.available(fields)
                    self.store.audit(event + "_pending", fields, status=202, submitted=True, reference=reference)
                    submitted = True
                    status, result = self.broker.call("/v2/orders", method="POST",
                                                      body={**fields, "client_order_id": reference})
                    order_id = result["id"]
                else:
                    fields = payload["fields"]
                    if payload["id"] != order_id:
                        raise ValueError("撤单预览与订单不匹配")
                    self.store.audit(event + "_pending", fields, status=202, submitted=True,
                                     order_id=order_id, reference=reference)
                    submitted = True
                    status, _ = self.broker.call(f"/v2/orders/{order_id}", method="DELETE")
                self.store.audit(event, fields, status, submitted=True, order_id=order_id, reference=reference)
            try:
                self.snapshot()
            except (BrokerError, KeyError):
                pass
            return {"id": order_id, "http_status": status}
        except (BrokerError, ValueError) as error:
            self.store.audit(event, fields, getattr(error, "status", 400), str(error),
                             submitted, order_id, reference)
            raise


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, value, content_type="application/json", cookie=None):
        content = value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(content)

    def session(self):
        try:
            cookie = SimpleCookie(self.headers.get("Cookie", ""))
            token = digest(cookie["session"].value)
        except (KeyError, CookieError):
            return None
        if self.server.desk.store.rows("SELECT 1 FROM session WHERE token=? AND expires>?",
                                       (token, int(time.time()))):
            return token
        return None

    def do_GET(self):
        self.dispatch(False)

    def do_POST(self):
        self.dispatch(True)

    def dispatch(self, post):
        desk = self.server.desk
        host = self.headers.get("Host", "")
        public_origin = getattr(self.server, "public_origin", "")
        public_request = bool(public_origin) and host == urlsplit(public_origin).netloc

        if not public_request and not re.fullmatch(
            r"(127\.0\.0\.1|localhost)(:[0-9]{1,5})?", host
        ):
            return self.reply(403, {"error": "访问地址不受支持"})
        if public_request and self.headers.get("X-Forwarded-Proto") != "https":
            return self.reply(403, {"error": "公网入口需要 HTTPS"})

        target = urlsplit(self.path)
        path = target.path
        files = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
                 "/style.css": ("style.css", "text/css")}
        try:
            if not post and path in files:
                name, mime = files[path]
                return self.reply(200, (STATIC / name).read_bytes(), mime + "; charset=utf-8")
            session = self.session()
            if not post and path == "/api/health" and not public_request and not session:
                if self.headers.get("Origin") or self.headers.get("Sec-Fetch-Site") not in (None, "same-origin", "none"):
                    return self.reply(403, {"error": "来源不可用"})
                return self.reply(200, desk.health())
            if not post:
                if not session:
                    return self.reply(401, {"error": "请登录"})
                return self.reply(200, desk.health() if path == "/api/health"
                                  else desk.read(path, parse_qs(target.query)))
            origin = self.headers.get("Origin")
            allowed_origins = (public_origin,) if public_request else (None, "http://" + host)
            if origin not in allowed_origins:
                return self.reply(403, {"error": "请求来源不匹配"})
            cookie_security = "; Secure" if public_request else ""
            length = int(self.headers.get("Content-Length", 0))
            if self.headers.get_content_type() != "application/json" or not 0 < length <= 8192:
                return self.reply(400, {"error": "需要 JSON 请求体"})
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError("需要 JSON 对象")
            if path == "/login":
                token = self.server.auth.login(body)
                if not token:
                    return self.reply(401, {"error": "账号、口令或动态验证码无效，或尝试次数过多"})
                return self.reply(200, {"ok": True}, cookie=
                                  f"session={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age=28800{cookie_security}")
            if not session:
                return self.reply(401, {"error": "请登录"})
            if path == "/logout":
                desk.store.execute("DELETE FROM session WHERE token=?", (session,))
                return self.reply(200, {"ok": True}, cookie=
                                  f"session=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0{cookie_security}")
            return self.reply(200, desk.write(path, body, session))
        except BrokerError as error:
            self.reply(error.status if 400 <= error.status < 600 else 502,
                       {"error": str(error), "http_status": error.status})
        except ValueError as error:
            self.reply(400, {"error": str(error) if not isinstance(error, json.JSONDecodeError) else "JSON 无效"})
        except Exception:
            self.reply(500, {"error": "服务器内部错误"})


def loop(task, seconds, on_error=None):
    while True:
        try:
            task()
        except Exception as error:
            if on_error:
                on_error(error)
        time.sleep(seconds)


def main():
    config = Path(".env")
    if config.exists():
        for line in config.read_text(encoding="utf-8-sig").splitlines():
            if line.strip() and not line.lstrip().startswith("#"):
                key, _, value = line.partition("=")
                os.environ.setdefault(key.strip(), value.strip())
    env = lambda key, default="": os.getenv(key) or default
    if env("BIND", "127.0.0.1") != "127.0.0.1":
        raise SystemExit("Only loopback binding is permitted")
    public_origin = env("PUBLIC_ORIGIN")
    if public_origin not in ("", "https://43.198.212.135"):
        raise SystemExit("PUBLIC_ORIGIN must be https://43.198.212.135")
    strategy_mode = env("CRYPTO_STRATEGY_MODE", "simulation")
    if strategy_mode not in ("simulation", "alpaca_paper"):
        raise SystemExit("CRYPTO_STRATEGY_MODE must be simulation or alpaca_paper")
    broker = Broker(env("ALPACA_API_KEY_ID"), env("ALPACA_API_SECRET_KEY"),
                    env("ALPACA_BASE_URL", PAPER), env("ALPACA_DATA_URL", DATA))
    symbols = tuple(env("SYMBOLS", ",".join(STOCKS)).split(","))
    qty, notional = Decimal(env("MAX_QTY", "1")), Decimal(env("MAX_NOTIONAL", "1000"))
    if not set(symbols) <= set(STOCKS) or not (0 < qty <= 1 and 0 < notional <= 1000):
        raise SystemExit("Stock scope or order limits exceed the assignment")
    if not broker.key or not broker.secret:
        raise SystemExit("Paper credentials are required")
    store = Store("data/papertool.db")
    desk = Desk(broker, store, symbols, qty, notional)
    desk.strategy_mode = strategy_mode
    auth = Auth(store, env("PAGE_USERNAME"), env("PAGE_PASSWORD"), env("TOTP_SECRET"))
    server = ThreadingHTTPServer(("127.0.0.1", int(env("PORT", "8080"))), Handler)
    server.desk, server.auth = desk, auth

    server.public_origin = public_origin

    def strategy_error(error):
        detail = str(error) if isinstance(error, (BrokerError, ValueError)) else "行情响应不完整"
        store.execute("INSERT OR REPLACE INTO strategy_state VALUES ('status',?)",
                      (json.dumps({"time": now(), "error": detail}),))

    Thread(target=loop, args=(desk.snapshot, 300), daemon=True).start()
    strategy_poll = poll_paper if strategy_mode == "alpaca_paper" else poll
    Thread(target=loop, args=(lambda: strategy_poll(broker, store), 15, strategy_error), daemon=True).start()
    with server:
        server.serve_forever()
