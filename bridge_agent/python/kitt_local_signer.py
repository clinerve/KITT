"""Loopback-only MT5 identity-checked HMAC signer; secret never enters the EA."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock

ROUTE = re.compile(r"^/live-api/profiles/(?P<profile>[A-Za-z0-9_-]{1,64})/bridge/(?P<route>discovery|heartbeat|signals/poll|signals/ack|execution/poll|execution/ack)$")
NONCE = re.compile(r"^[A-Za-z0-9_-]{16,128}$")
MAX_BODY = 8 * 1024 * 1024
MT5_LOCK = Lock()


def load_env(path: Path) -> None:
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def classify_broker(server: str, company: str = "") -> str:
    value = f"{server} {company}".lower()
    if "headway" in value or "jarocel" in value:
        return "HEADWAY"
    if "exness" in value:
        return "EXNESS"
    return ""


def canonical_message(timestamp: str, nonce: str, method: str, path: str, body: bytes) -> bytes:
    return (timestamp.encode("ascii") + b"\n" + nonce.encode("ascii") + b"\n"
            + method.upper().encode("ascii") + b"\n" + path.encode("utf-8") + b"\n" + body)


def signature(secret: str, timestamp: str, nonce: str, method: str, path: str, body: bytes) -> str:
    return hmac.new(secret.encode("utf-8"),
                    canonical_message(timestamp, nonce, method, path, body),
                    hashlib.sha256).hexdigest()


def validate(data: dict, secret: str, profile: str, account: dict, now: int | None = None) -> str:
    if not isinstance(data, dict) or data.get("method") != "POST":
        raise ValueError("only POST requests are allowed")
    path, body_text = data.get("path"), data.get("body")
    timestamp, nonce = str(data.get("timestamp", "")), str(data.get("nonce", ""))
    if not isinstance(path, str) or not isinstance(body_text, str):
        raise ValueError("path and body are required")
    route = ROUTE.fullmatch(path)
    if not route:
        raise ValueError("route path is not in the permitted route set")
    if route.group("profile") != profile:
        raise ValueError("KITT profile does not match the local signer profile")
    if not timestamp.isdigit() or abs(int(time.time() if now is None else now) - int(timestamp)) > 60:
        raise ValueError("timestamp outside allowed clock window")
    if not NONCE.fullmatch(nonce):
        raise ValueError("invalid request nonce")
    body = body_text.encode("utf-8")
    if len(body) > MAX_BODY:
        raise ValueError("payload too large")
    payload = json.loads(body)
    if not isinstance(payload, dict):
        raise ValueError("bridge payload must be a JSON object")
    login, server = str(account.get("login") or ""), str(account.get("server") or "")
    broker = classify_broker(server, str(account.get("company") or ""))
    if not login.isdigit() or not server or not broker:
        raise ValueError("MT5 account unavailable or broker unrecognized")
    route_name = route.group("route")
    if route_name in {"discovery", "heartbeat"}:
        if (str(payload.get("account_id") or "") != login or payload.get("server") != server
                or payload.get("broker") != broker):
            raise ValueError(f"{route_name} identity does not match active MT5 account")
    if route_name == "heartbeat" and payload.get("authenticated") is not True:
        raise ValueError("heartbeat identity does not match active MT5 account")
    if route_name == "discovery":
        expected_mode = {"0": "DEMO", "1": "CONTEST", "2": "REAL"}.get(str(account.get("trade_mode")), "UNKNOWN")
        terminal_id = payload.get("terminal_id")
        if (payload.get("platform") != "MT5"
                or not isinstance(terminal_id, str)
                or not 16 <= len(terminal_id) <= 128
                or payload.get("account_trade_mode") != expected_mode):
            raise ValueError("discovery terminal identity does not match active MT5 account")
    if route_name.startswith("execution/") and str(account.get("trade_mode")) != "0":
        raise ValueError("execution signing is locked to MT5 demo accounts")
    return signature(secret, timestamp, nonce, "POST", path, body)


def mt5_account() -> dict:
    # MetaTrader5 is a process-global API. Serialize initialize/read/shutdown so
    # concurrent HTTP requests cannot tear down one another's terminal session.
    with MT5_LOCK:
        import MetaTrader5 as mt5
        if not mt5.initialize():
            raise RuntimeError(f"MT5 initialize failed: {mt5.last_error()}")
        try:
            info = mt5.account_info()
            if info is None:
                raise RuntimeError(f"MT5 account unavailable: {mt5.last_error()}")
            return {"login": str(info.login), "server": str(info.server),
                    "company": str(info.company), "trade_mode": str(info.trade_mode)}
        finally:
            mt5.shutdown()


class Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        if self.path != "/sign":
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 1 or length > MAX_BODY + 16384:
                raise ValueError("invalid request size")
            data = json.loads(self.rfile.read(length).decode("utf-8"))
            result = validate(data, self.server.secret, self.server.profile, mt5_account())
            output = result.encode("ascii")
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=ascii")
            self.send_header("Content-Length", str(len(output)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(output)
        except Exception as exc:
            output = str(exc).encode("utf-8", errors="replace")[:500]
            self.send_response(403)
            self.send_header("Content-Length", str(len(output)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(output)

    def log_message(self, fmt: str, *args) -> None:
        print("KITT signer:", fmt % args)


def main() -> None:
    root = Path(__file__).resolve().parents[2]
    load_env(root / ".env")
    secret = os.environ.get("LIVE_BRIDGE_SHARED_SECRET", "")
    profile = os.environ.get("KITT_PROFILE_ID", "default")
    if len(secret) < 32:
        raise SystemExit("Set LIVE_BRIDGE_SHARED_SECRET in KITT .env (32+ characters).")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", profile):
        raise SystemExit("Invalid KITT_PROFILE_ID.")
    server = ThreadingHTTPServer(("127.0.0.1", 8765), Handler)
    server.secret, server.profile = secret, profile
    print(f"KITT local signer ready at 127.0.0.1:8765 for profile {profile}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
