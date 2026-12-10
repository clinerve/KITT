import pytest
from app.live.bridge import BridgeAuthenticationError, sign_bridge_message, verify_bridge_signature

SECRET = "test-only-bridge-secret-that-is-at-least-32-bytes"
BODY = b'{"broker":"HEADWAY","account_id":"12345"}'

def test_bridge_signature_accepts_valid_fresh_request():
    timestamp, nonce = "1765380000", "nonce_for_test_0001"
    signature = sign_bridge_message(SECRET, timestamp, nonce, "POST", "/live-api/profiles/default/bridge/heartbeat", BODY)
    verify_bridge_signature(SECRET, timestamp, nonce, "POST", "/live-api/profiles/default/bridge/heartbeat", BODY, signature, now=1765380000)

def test_bridge_signature_rejects_tampered_body():
    timestamp, nonce = "1765380000", "nonce_for_test_0002"
    signature = sign_bridge_message(SECRET, timestamp, nonce, "POST", "/live-api/profiles/default/bridge/heartbeat", BODY)
    with pytest.raises(BridgeAuthenticationError, match="signature is invalid"):
        verify_bridge_signature(SECRET, timestamp, nonce, "POST", "/live-api/profiles/default/bridge/heartbeat", BODY + b" ", signature, now=1765380000)

def test_bridge_signature_rejects_stale_request():
    timestamp, nonce = "1765380000", "nonce_for_test_0003"
    signature = sign_bridge_message(SECRET, timestamp, nonce, "POST", "/live-api/profiles/default/bridge/heartbeat", BODY)
    with pytest.raises(BridgeAuthenticationError, match="clock window"):
        verify_bridge_signature(SECRET, timestamp, nonce, "POST", "/live-api/profiles/default/bridge/heartbeat", BODY, signature, now=1765380100)

def test_bridge_signature_rejects_short_secret():
    with pytest.raises(BridgeAuthenticationError, match="at least 32"):
        sign_bridge_message("too-short", "1765380000", "nonce_for_test_0004", "POST", "/live-api/profiles/default/bridge/heartbeat", BODY)


def test_bridge_signature_is_bound_to_http_path():
    timestamp, nonce = "1765380000", "nonce_for_test_0005"
    signature = sign_bridge_message(SECRET, timestamp, nonce, "POST", "/live-api/profiles/a/bridge/heartbeat", BODY)
    with pytest.raises(BridgeAuthenticationError, match="signature is invalid"):
        verify_bridge_signature(SECRET, timestamp, nonce, "POST", "/live-api/profiles/b/bridge/heartbeat", BODY, signature, now=1765380000)
