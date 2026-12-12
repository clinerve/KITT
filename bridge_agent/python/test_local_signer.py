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

    def test_account_mismatch_rejected(self):
        request = self.request(payload={"account_id": "1", "server": "Headway-Demo",
                                        "broker": "HEADWAY", "authenticated": True})
        with self.assertRaisesRegex(ValueError, "identity"):
            validate(request, "x" * 40, "default", self.account, now=123)

    def test_profile_mismatch_rejected(self):
        request = self.request()
        request["path"] = request["path"].replace("/default/", "/other/")
        with self.assertRaisesRegex(ValueError, "route/profile"):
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
        with self.assertRaisesRegex(ValueError, "route/profile"):
            validate(request, "x" * 40, "default", self.account, now=123)


if __name__ == "__main__":
    unittest.main()
