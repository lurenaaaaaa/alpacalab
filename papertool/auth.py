import base64
import hashlib
import hmac
import secrets
import time


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def totp(key, step):
    raw = hmac.digest(key, step.to_bytes(8, "big"), "sha1")
    offset = raw[-1] & 15
    return f"{(int.from_bytes(raw[offset:offset + 4], 'big') & 0x7fffffff) % 1000000:06d}"


class Auth:
    def __init__(self, store, username, password, seed):
        self.store = store
        self.username = digest(username)
        self.salt = secrets.token_bytes(16)
        self.password = self.hash_password(password)
        normalized = seed.strip().upper()
        self.key = base64.b32decode(normalized + "=" * (-len(normalized) % 8))
        if len(self.key) < 20 or len(password) < 12 or not username:
            raise ValueError("Configure username, password (12+ chars) and a 160-bit TOTP seed")

    def hash_password(self, value):
        return hashlib.pbkdf2_hmac("sha256", value.encode(), self.salt, 600000)

    def login(self, data):
        timestamp = int(time.time())
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            state = db.execute("SELECT * FROM auth_state WHERE id=1").fetchone()
            window = state["window"]
            failures = state["failures"]
            if timestamp - window >= 300:
                window, failures = timestamp, 0
            if failures >= 8:
                return None
            identity = hmac.compare_digest(self.username, digest(str(data.get("username", ""))))
            password = hmac.compare_digest(self.password, self.hash_password(str(data.get("password", ""))))
            code = str(data.get("totp", "")).encode()
            step = timestamp // 30
            matching = next((s for s in (step, step - 1, step + 1)
                             if s > state["last_step"] and hmac.compare_digest(totp(self.key, s).encode(), code)), None)
            if not (identity and password and matching is not None):
                db.execute("UPDATE auth_state SET window=?, failures=? WHERE id=1", (window, failures + 1))
                return None
            token = secrets.token_urlsafe(32)
            db.execute("UPDATE auth_state SET last_step=?, failures=0 WHERE id=1", (matching,))
            db.execute("DELETE FROM session WHERE expires<=?", (timestamp,))
            db.execute("DELETE FROM preview WHERE expires<=?", (timestamp,))
            db.execute("INSERT INTO session VALUES (?,?)", (digest(token), timestamp + 28800))
            return token
