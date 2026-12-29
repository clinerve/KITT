"""Loopback-only MT5 identity-checked HMAC signer; secret never enters the EA."""
from __future__ import annotations

import atexit
import argparse
import hashlib
import hmac
import json
import os
import re
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock

ROUTE = re.compile(r"^/live-api/profiles/(?P<profile>[A-Za-z0-9_-]{1,64})/bridge/(?P<route>discovery|heartbeat|quote|signals/poll|signals/ack|execution/poll|execution/ack)$")
NONCE = re.compile(r"^[A-Za-z0-9_-]{16,128}$")
MAX_BODY = 8 * 1024 * 1024
MT5_LOCK = Lock()
_MT5_SESSION_READY = False
_MT5_TERMINAL_PATH: str | None = None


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
    if route_name in {"discovery", "heartbeat", "quote"}:
        observed_server = payload.get("server_name") if route_name == "quote" else payload.get("server")
        if (str(payload.get("account_id") or "") != login or observed_server != server
                or payload.get("broker") != broker):
            raise ValueError(f"{route_name} identity does not match active MT5 account")
    if route_name in {"discovery", "heartbeat", "quote", "signals/poll", "signals/ack", "execution/poll", "execution/ack"}:
        expected_terminal_id = str(account.get("terminal_id") or "")
        supplied_terminal_id = str(payload.get("terminal_id") or "")
        if (not re.fullmatch(r"[0-9a-f]{32}", expected_terminal_id)
                or supplied_terminal_id != expected_terminal_id):
            raise ValueError(f"{route_name} terminal identity does not match the configured MT5 terminal")
    if route_name == "heartbeat" and payload.get("authenticated") is not True:
        raise ValueError("heartbeat identity does not match active MT5 account")
    if route_name == "discovery":
        expected_mode = {"0": "DEMO", "1": "CONTEST", "2": "REAL"}.get(str(account.get("trade_mode")), "UNKNOWN")
        if (payload.get("platform") != "MT5"
                or payload.get("account_trade_mode") != expected_mode):
            raise ValueError("discovery terminal identity does not match active MT5 account")
    if route_name.startswith("execution/") and str(account.get("trade_mode")) not in {"0", "2"}:
        raise ValueError("execution signing requires an MT5 DEMO or REAL account")
    return signature(secret, timestamp, nonce, "POST", path, body)


def _initialise_mt5(mt5) -> bool:
    """Attach this signer to its configured terminal, never an arbitrary default terminal."""
    if _MT5_TERMINAL_PATH:
        return bool(mt5.initialize(path=_MT5_TERMINAL_PATH))
    return bool(mt5.initialize())


def mt5_account() -> dict:
    """Read live account and terminal identity from this signer's own MT5 IPC session."""
    global _MT5_SESSION_READY
    with MT5_LOCK:
        import MetaTrader5 as mt5

        if not _MT5_SESSION_READY:
            if not _initialise_mt5(mt5):
                raise RuntimeError(f"MT5 initialize failed: {mt5.last_error()}")
            _MT5_SESSION_READY = True

        info = mt5.account_info()
        if info is None:
            first_error = mt5.last_error()
            # Recover once if the terminal IPC session was lost; fail closed if
            # the active account still cannot be read after reconnecting.
            mt5.shutdown()
            _MT5_SESSION_READY = False
            if not _initialise_mt5(mt5):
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

        terminal = mt5.terminal_info()
        data_path = str(getattr(terminal, "data_path", "") or "") if terminal is not None else ""
        if not data_path:
            raise RuntimeError("MT5 terminal data path is unavailable; terminal identity cannot be verified.")
        terminal_id = hashlib.sha256(data_path.encode("utf-8")).hexdigest()[:32]

        # Read identity on every signing request so account and terminal switches
        # are detected before the signer can authorize a request.
        return {"login": str(info.login), "server": str(info.server),
                "company": str(info.company), "trade_mode": str(info.trade_mode),
                "terminal_id": terminal_id}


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

def configured_mt5_account(server) -> dict:
    """Return the active account only while the signer remains on its startup terminal."""
    account = mt5_account()
    expected_terminal_id = str(getattr(server, "terminal_id", "") or "")
    if expected_terminal_id and account.get("terminal_id") != expected_terminal_id:
        raise ValueError("Active MT5 terminal changed after signer startup; restart the profile-bound signer.")
    return account


class KITTSignerHTTPServer(ThreadingHTTPServer):
    # MT5 may issue closely spaced signing requests while discovery, heartbeat,
    # and polling timers converge. Keep a modest local accept backlog so a
    # short burst does not become a loopback connection refusal.
    request_queue_size = 32
    daemon_threads = True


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
                result = validate(data, self.server.secret, self.server.profile, configured_mt5_account(self.server))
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

def main(argv: list[str] | None = None) -> None:
    global _MT5_TERMINAL_PATH
    root = Path(__file__).resolve().parents[2]
    load_env(root / ".env")
    parser = argparse.ArgumentParser(description="Run one profile-bound local MT5 HMAC signer.")
    parser.add_argument("--profile", default=os.environ.get("KITT_PROFILE_ID", "default"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("KITT_SIGNER_PORT", "8765")))
    parser.add_argument("--terminal-path", default=os.environ.get("KITT_MT5_TERMINAL_PATH", ""))
    args = parser.parse_args(argv)
    secret = os.environ.get("LIVE_BRIDGE_SHARED_SECRET", "")
    profile = args.profile.strip()
    port = args.port
    terminal_path = args.terminal_path.strip()
    if len(secret) < 32:
        raise SystemExit("Set LIVE_BRIDGE_SHARED_SECRET in KITT .env (32+ characters).")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", profile):
        raise SystemExit("Invalid signer profile ID.")
    if not 1024 <= port <= 65535:
        raise SystemExit("Signer port must be between 1024 and 65535.")
    if terminal_path:
        terminal_exe = Path(terminal_path).expanduser()
        if not terminal_exe.is_absolute() or not terminal_exe.is_file():
            raise SystemExit("Configured MT5 terminal path must be an existing absolute terminal64.exe path.")
        _MT5_TERMINAL_PATH = str(terminal_exe)

    # Establish the selected terminal session before accepting requests. Every
    # signing request rechecks its live account and data-path fingerprint.
    try:
        account = mt5_account()
    except Exception as exc:
        raise SystemExit(f"KITT signer could not establish the configured MT5 terminal session: {exc}") from exc

    server = KITTSignerHTTPServer(("127.0.0.1", port), Handler)
    server.secret, server.profile = secret, profile
    server.terminal_id = account["terminal_id"]
    print(
        f"KITT local signer ready at 127.0.0.1:{port} for profile {profile}; "
        f"terminal fingerprint {account['terminal_id']}"
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        shutdown_mt5()

if __name__ == "__main__":
    main()
