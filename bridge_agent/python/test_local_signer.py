import json
import unittest
from kitt_local_signer import classify_broker, signature, validate


class SignerTests(unittest.TestCase):
    def setUp(self):
        self.account = {"login": "6475712", "server": "Headway-Demo",
                        "company": "Jarocel (Pty) Ltd", "trade_mode": "0"}

    def request(self, route="heartbeat", payload=None):
        if payload is None:
            payload = {"account_id": "6475712", "server": "Headway-Demo",
                       "broker": "HEADWAY", "authenticated": True}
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

    def test_real_execution_rejected(self):
        self.account["trade_mode"] = "2"
        with self.assertRaisesRegex(ValueError, "demo"):
            validate(self.request("execution/poll", {"limit": 1}), "x" * 40,
                     "default", self.account, now=123)

    def test_stale_timestamp_rejected(self):
        with self.assertRaisesRegex(ValueError, "timestamp"):
            validate(self.request(), "x" * 40, "default", self.account, now=200)

    def test_route_allowlist_rejected(self):
        request = self.request()
        request["path"] += "/orders"
        with self.assertRaisesRegex(ValueError, "route path is not in the permitted route set"):
            validate(request, "x" * 40, "default", self.account, now=123)


    def test_demo_execution_signature_allowed(self):
        request = self.request("execution/poll", {"limit": 1})
        result = validate(request, "x" * 40, "default", self.account, now=123)
        self.assertEqual(len(result), 64)

    def test_live_execution_ack_rejected(self):
        self.account["trade_mode"] = "2"
        with self.assertRaisesRegex(ValueError, "demo"):
            validate(self.request("execution/ack", {"command_id": "x", "outcome": "REJECTED"}),
                     "x" * 40, "default", self.account, now=123)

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


if __name__ == "__main__":
    unittest.main()
