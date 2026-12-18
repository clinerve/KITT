"""Loopback-only MT5 identity-checked HMAC signer; secret never enters the EA."""
from __future__ import annotations

import atexit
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
_MT5_SESSION_READY = False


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
    """Read live account identity while reusing the signer's MT5 IPC session."""
    global _MT5_SESSION_READY
    with MT5_LOCK:
        import MetaTrader5 as mt5

        if not _MT5_SESSION_READY:
            if not mt5.initialize():
                raise RuntimeError(f"MT5 initialize failed: {mt5.last_error()}")
            _MT5_SESSION_READY = True

        info = mt5.account_info()
        if info is None:
            first_error = mt5.last_error()
            # Recover once if the terminal IPC session was lost; fail closed if
            # the active account still cannot be read after reconnecting.
            mt5.shutdown()
            _MT5_SESSION_READY = False
            if not mt5.initialize():
                raise RuntimeError(
                    f"MT5 reconnect failed: {mt5.last_error()} (previous error: {first_error})"
                )
            _MT5_SESSION_READY = True
            info = mt5.account_info()
            if info is None:
                error = mt5.last_error()
                mt5.shutdown()
                _MT5_SESSION_READY = False
                raise RuntimeError(f"MT5 account unavailable after reconnect: {error}")

        # Do not cache the identity: account switches are detected on every
        # signing request and remain subject to validate()'s identity checks.
        return {"login": str(info.login), "server": str(info.server),
                "company": str(info.company), "trade_mode": str(info.trade_mode)}


def shutdown_mt5() -> None:
    """Release the persistent MT5 IPC session when the signer exits."""
    global _MT5_SESSION_READY
    with MT5_LOCK:
        if not _MT5_SESSION_READY:
            return
        import MetaTrader5 as mt5
        try:
            mt5.shutdown()
        finally:
            _MT5_SESSION_READY = False


atexit.register(shutdown_mt5)

class Handler(BaseHTTPRequestHandler):
    def _send_response(self, status: int, output: bytes) -> None:
        # A timed-out MT5 WebRequest can close the socket before the signer
        # writes. Do not retry a failed response as a second HTTP 403 response.
        self.close_connection = True
        try:
            self.send_response(status)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(output)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(output)
        except ConnectionError as exc:
            self.log_message("client disconnected before response completed: %s",
                             type(exc).__name__)

    def do_POST(self) -> None:
        started = time.perf_counter()
        status = 200
        if self.path != "/sign":
            status, output = 404, b"not found"
        else:
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length < 1 or length > MAX_BODY + 16384:
                    raise ValueError("invalid request size")
                data = json.loads(self.rfile.read(length).decode("utf-8"))
                result = validate(data, self.server.secret, self.server.profile, mt5_account())
                output = result.encode("ascii")
            except Exception as exc:
                status = 403
                output = str(exc).encode("utf-8", errors="replace")[:500]

        elapsed_ms = (time.perf_counter() - started) * 1000.0
        self.log_message("POST %s status=%d duration_ms=%.1f",
                         self.path, status, elapsed_ms)
        self._send_response(status, output)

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

    # Establish the MT5 session before accepting requests. Each /sign call
    # still reads account_info() live under MT5_LOCK.
    try:
        mt5_account()
    except Exception as exc:
        raise SystemExit(f"KITT signer could not establish the MT5 account session: {exc}") from exc

    server = ThreadingHTTPServer(("127.0.0.1", 8765), Handler)
    server.secret, server.profile = secret, profile
    print(f"KITT local signer ready at 127.0.0.1:8765 for profile {profile}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        shutdown_mt5()

if __name__ == "__main__":
    main()
