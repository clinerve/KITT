import hashlib
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import kitt_local_signer as signer
from kitt_local_signer import classify_broker, signature, validate


class SignerTests(unittest.TestCase):
    def setUp(self):
        self.account = {"login": "6475712", "server": "Headway-Demo",
                        "company": "Jarocel (Pty) Ltd", "trade_mode": "0",
                        "terminal_id": "a" * 32}

    def request(self, route="heartbeat", payload=None):
        if payload is None:
            payload = {"account_id": "6475712", "server": "Headway-Demo",
                       "broker": "HEADWAY", "authenticated": True,
                       "terminal_id": "a" * 32}
        return {"method": "POST", "path": f"/live-api/profiles/default/bridge/{route}",
                "body": json.dumps(payload, separators=(",", ":")),
                "timestamp": "123", "nonce": "12345678901234567890"}

    def test_broker_classification(self):
        self.assertEqual(classify_broker("Headway-Demo", "Jarocel"), "HEADWAY")
        self.assertEqual(classify_broker("Exness-MT5Trial"), "EXNESS")
        self.assertEqual(classify_broker("Unknown-Demo"), "")

    def test_valid_heartbeat_signature(self):
        request = self.request()
        result = validate(request, "x" * 40, "default", self.account, now=123)
        self.assertEqual(result, signature("x" * 40, "123", request["nonce"], "POST",
                                           request["path"], request["body"].encode()))

    def test_valid_authenticated_quote_tick_signature(self):
        request = self.request("quote", {
            "broker": "HEADWAY", "account_id": "6475712",
            "terminal_id": "a" * 32, "server_name": "Headway-Demo",
            "symbol": "XAUUSD", "broker_symbol": "XAUUSD",
            "bid": 2300.0, "ask": 2300.1, "tick_time_msc": 1765380000000,
        })
        result = validate(request, "x" * 40, "default", self.account, now=123)
        self.assertEqual(len(result), 64)

    def test_quote_tick_rejects_another_terminal_or_server(self):
        request = self.request("quote", {
            "broker": "HEADWAY", "account_id": "6475712",
            "terminal_id": "b" * 32, "server_name": "Headway-Demo",
            "symbol": "XAUUSD", "broker_symbol": "XAUUSD",
            "bid": 2300.0, "ask": 2300.1, "tick_time_msc": 1765380000000,
        })
        with self.assertRaisesRegex(ValueError, "terminal identity"):
            validate(request, "x" * 40, "default", self.account, now=123)
        payload = json.loads(request["body"])
        payload["terminal_id"] = "a" * 32
        payload["server_name"] = "Headway-Live"
        request["body"] = json.dumps(payload, separators=(",", ":"))
        with self.assertRaisesRegex(ValueError, "quote identity"):
            validate(request, "x" * 40, "default", self.account, now=123)

    def test_valid_demo_discovery_signature(self):
        request = self.request("discovery", {
            "broker": "HEADWAY", "account_id": "6475712",
            "terminal_id": "a" * 32, "server": "Headway-Demo",
            "account_trade_mode": "DEMO", "platform": "MT5",
        })
        result = validate(request, "x" * 40, "default", self.account, now=123)
        self.assertEqual(len(result), 64)

    def test_discovery_rejects_different_account_or_terminal_identity(self):
        request = self.request("discovery", {
            "broker": "HEADWAY", "account_id": "9999999",
            "terminal_id": "a" * 32, "server": "Headway-Demo",
            "account_trade_mode": "DEMO", "platform": "MT5",
        })
        with self.assertRaisesRegex(ValueError, "discovery identity"):
            validate(request, "x" * 40, "default", self.account, now=123)

    def test_discovery_rejects_invalid_terminal_fingerprint(self):
        request = self.request("discovery", {
            "broker": "HEADWAY", "account_id": "6475712",
            "terminal_id": "short", "server": "Headway-Demo",
            "account_trade_mode": "DEMO", "platform": "MT5",
        })
        with self.assertRaisesRegex(ValueError, "terminal identity"):
            validate(request, "x" * 40, "default", self.account, now=123)

    def test_discovery_rejects_account_mode_mismatch(self):
        request = self.request("discovery", {
            "broker": "HEADWAY", "account_id": "6475712",
            "terminal_id": "a" * 32, "server": "Headway-Demo",
            "account_trade_mode": "REAL", "platform": "MT5",
        })
        with self.assertRaisesRegex(ValueError, "terminal identity"):
            validate(request, "x" * 40, "default", self.account, now=123)

    def test_account_mismatch_rejected(self):
        request = self.request(payload={"account_id": "1", "server": "Headway-Demo",
                                        "broker": "HEADWAY", "authenticated": True})
        with self.assertRaisesRegex(ValueError, "identity"):
            validate(request, "x" * 40, "default", self.account, now=123)

    def test_profile_mismatch_rejected(self):
        request = self.request()
        request["path"] = request["path"].replace("/default/", "/other/")
        with self.assertRaisesRegex(ValueError, "KITT profile does not match"):
            validate(request, "x" * 40, "default", self.account, now=123)

    def test_real_execution_signature_allowed(self):
        self.account["trade_mode"] = "2"
        request = self.request("execution/poll", {"limit": 1, "terminal_id": "a" * 32})
        result = validate(request, "x" * 40, "default", self.account, now=123)
        self.assertEqual(len(result), 64)

    def test_contest_execution_signing_rejected(self):
        self.account["trade_mode"] = "1"
        with self.assertRaisesRegex(ValueError, "DEMO or REAL"):
            validate(self.request("execution/poll", {"limit": 1, "terminal_id": "a" * 32}),
                     "x" * 40, "default", self.account, now=123)

    def test_heartbeat_rejects_another_terminal_fingerprint(self):
        request = self.request()
        payload = json.loads(request["body"])
        payload["terminal_id"] = "b" * 32
        request["body"] = json.dumps(payload, separators=(",", ":"))
        with self.assertRaisesRegex(ValueError, "terminal identity"):
            validate(request, "x" * 40, "default", self.account, now=123)

    def test_execution_rejects_another_terminal_fingerprint(self):
        request = self.request("execution/poll", {"limit": 1, "terminal_id": "b" * 32})
        with self.assertRaisesRegex(ValueError, "terminal identity"):
            validate(request, "x" * 40, "default", self.account, now=123)

    def test_signal_routes_require_the_configured_terminal_fingerprint(self):
        request = self.request("signals/poll", {"limit": 1, "terminal_id": "a" * 32})
        self.assertEqual(len(validate(request, "x" * 40, "default", self.account, now=123)), 64)
        request = self.request("signals/ack", {
            "signal_id": "signal-001", "terminal_id": "b" * 32,
            "outcome": "RECEIVED", "reason": "",
        })
        with self.assertRaisesRegex(ValueError, "terminal identity"):
            validate(request, "x" * 40, "default", self.account, now=123)

    def test_stale_timestamp_rejected(self):
        with self.assertRaisesRegex(ValueError, "timestamp"):
            validate(self.request(), "x" * 40, "default", self.account, now=200)

    def test_route_allowlist_rejected(self):
        request = self.request()
        request["path"] += "/orders"
        with self.assertRaisesRegex(ValueError, "route path is not in the permitted route set"):
            validate(request, "x" * 40, "default", self.account, now=123)


    def test_demo_execution_signature_allowed(self):
        request = self.request("execution/poll", {"limit": 1, "terminal_id": "a" * 32})
        result = validate(request, "x" * 40, "default", self.account, now=123)
        self.assertEqual(len(result), 64)

    def test_real_execution_ack_signature_allowed(self):
        self.account["trade_mode"] = "2"
        request = self.request("execution/ack", {
            "command_id": "x", "outcome": "REJECTED", "terminal_id": "a" * 32,
        })
        result = validate(request, "x" * 40, "default", self.account, now=123)
        self.assertEqual(len(result), 64)

    def test_unrecognized_broker_rejected(self):
        self.account["server"] = "Unknown-Demo"
        self.account["company"] = "Unknown Broker"
        with self.assertRaisesRegex(ValueError, "unrecognized"):
            validate(self.request(), "x" * 40, "default", self.account, now=123)

    def test_heartbeat_server_mismatch_rejected(self):
        request = self.request()
        payload = json.loads(request["body"])
        payload["server"] = "Headway-Live"
        request["body"] = json.dumps(payload, separators=(",", ":"))
        with self.assertRaisesRegex(ValueError, "identity"):
            validate(request, "x" * 40, "default", self.account, now=123)

    def test_heartbeat_broker_mismatch_rejected(self):
        request = self.request()
        payload = json.loads(request["body"])
        payload["broker"] = "EXNESS"
        request["body"] = json.dumps(payload, separators=(",", ":"))
        with self.assertRaisesRegex(ValueError, "identity"):
            validate(request, "x" * 40, "default", self.account, now=123)

    def test_unauthenticated_heartbeat_rejected(self):
        request = self.request()
        payload = json.loads(request["body"])
        payload["authenticated"] = False
        request["body"] = json.dumps(payload, separators=(",", ":"))
        with self.assertRaisesRegex(ValueError, "identity"):
            validate(request, "x" * 40, "default", self.account, now=123)

    def test_non_post_method_rejected(self):
        request = self.request()
        request["method"] = "GET"
        with self.assertRaisesRegex(ValueError, "POST"):
            validate(request, "x" * 40, "default", self.account, now=123)

    def test_invalid_nonce_rejected(self):
        request = self.request()
        request["nonce"] = "short"
        with self.assertRaisesRegex(ValueError, "nonce"):
            validate(request, "x" * 40, "default", self.account, now=123)

    def test_non_object_payload_rejected(self):
        request = self.request()
        request["body"] = "[]"
        with self.assertRaisesRegex(ValueError, "JSON object"):
            validate(request, "x" * 40, "default", self.account, now=123)


class SignerSessionTests(unittest.TestCase):
    def setUp(self):
        signer._MT5_SESSION_READY = False

    def test_session_is_reused_and_account_identity_is_read_live(self):
        class FakeMT5:
            def __init__(self):
                self.initialize_calls = 0
                self.shutdown_calls = 0
                self.account_info_calls = 0
                self.info = SimpleNamespace(
                    login=6475712, server="Headway-Demo",
                    company="Jarocel (Pty) Ltd", trade_mode=0,
                )

            def initialize(self, **kwargs):
                self.initialize_calls += 1
                self.initialize_kwargs = kwargs
                return True

            def terminal_info(self):
                return SimpleNamespace(data_path="C:\\MT5\\Data")

            def account_info(self):
                self.account_info_calls += 1
                return self.info

            def shutdown(self):
                self.shutdown_calls += 1
                return True

            def last_error(self):
                return (0, "no error")

        fake = FakeMT5()
        with patch.dict("sys.modules", {"MetaTrader5": fake}):
            first = signer.mt5_account()
            fake.info.login = 7654321
            second = signer.mt5_account()

            self.assertEqual(first["login"], "6475712")
            self.assertEqual(second["login"], "7654321")
            self.assertEqual(fake.initialize_calls, 1)
            self.assertEqual(fake.account_info_calls, 2)
            self.assertEqual(first["terminal_id"], hashlib.sha256(b"C:\\MT5\\Data").hexdigest()[:32])
            self.assertEqual(fake.shutdown_calls, 0)

            signer.shutdown_mt5()
            self.assertEqual(fake.shutdown_calls, 1)
        self.assertFalse(signer._MT5_SESSION_READY)

    def test_session_reconnects_once_after_account_info_is_lost(self):
        class FakeMT5:
            def __init__(self):
                self.initialize_calls = 0
                self.shutdown_calls = 0
                self.account_results = [
                    None,
                    SimpleNamespace(
                        login=6475712, server="Headway-Demo",
                        company="Jarocel (Pty) Ltd", trade_mode=0,
                    ),
                ]

            def initialize(self, **kwargs):
                self.initialize_calls += 1
                return True

            def terminal_info(self):
                return SimpleNamespace(data_path="C:\\MT5\\Data")

            def account_info(self):
                return self.account_results.pop(0)

            def shutdown(self):
                self.shutdown_calls += 1
                return True

            def last_error(self):
                return (-10004, "IPC connection lost")

        fake = FakeMT5()
        with patch.dict("sys.modules", {"MetaTrader5": fake}):
            account = signer.mt5_account()
            self.assertEqual(account["login"], "6475712")
            self.assertEqual(fake.initialize_calls, 2)
            self.assertEqual(fake.shutdown_calls, 1)

            signer.shutdown_mt5()
            self.assertEqual(fake.shutdown_calls, 2)
        self.assertFalse(signer._MT5_SESSION_READY)


    def test_signer_rejects_terminal_identity_change_after_startup(self):
        class FakeServer:
            terminal_id = "a" * 32

        with patch.object(signer, "mt5_account", return_value={"terminal_id": "b" * 32}):
            with self.assertRaisesRegex(ValueError, "changed after signer startup"):
                signer.configured_mt5_account(FakeServer())

    def test_signer_accepts_its_pinned_terminal_identity(self):
        class FakeServer:
            terminal_id = "a" * 32

        expected = {"terminal_id": "a" * 32, "login": "123"}
        with patch.object(signer, "mt5_account", return_value=expected):
            self.assertEqual(signer.configured_mt5_account(FakeServer()), expected)

    def test_configured_terminal_path_is_used_for_initialise(self):
        class FakeMT5:
            def initialize(self, **kwargs):
                self.initialize_kwargs = kwargs
                return True

            def terminal_info(self):
                return SimpleNamespace(data_path="D:\\MT5Real\\Data")

            def account_info(self):
                return SimpleNamespace(
                    login=123456, server="Headway-Live",
                    company="Jarocel (Pty) Ltd", trade_mode=2,
                )

            def shutdown(self):
                return True

            def last_error(self):
                return (0, "no error")

        fake = FakeMT5()
        original_path = signer._MT5_TERMINAL_PATH
        signer._MT5_TERMINAL_PATH = "D:\\MT5Real\\terminal64.exe"
        try:
            with patch.dict("sys.modules", {"MetaTrader5": fake}):
                account = signer.mt5_account()
                self.assertEqual(fake.initialize_kwargs, {"path": "D:\\MT5Real\\terminal64.exe"})
                self.assertEqual(account["trade_mode"], "2")
                self.assertEqual(account["terminal_id"],
                                 hashlib.sha256(b"D:\\MT5Real\\Data").hexdigest()[:32])
                signer.shutdown_mt5()
        finally:
            signer._MT5_TERMINAL_PATH = original_path
            signer._MT5_SESSION_READY = False


if __name__ == "__main__":
    unittest.main()
