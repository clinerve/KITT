from bridge_agent.python.kitt_local_signer import validate


VALID_REQUEST = {
    "method": "POST",
    "path": "/live-api/profiles/default/bridge/signals/poll",
    "body": "{}",
    "timestamp": "1765380000",
    "nonce": "nonce_for_test_0001",
}


VALID_ACCOUNT = {
    "login": "12345",
    "server": "Headway-Demo",
    "company": "Headway",
    "trade_mode": "0",
}


def test_signer_distinguishes_unpermitted_route_path():
    request = {**VALID_REQUEST, "path": "/live-api/profiles/default/broker/discovery"}

    try:
        validate(request, "test-secret-that-is-at-least-32-characters", "default", VALID_ACCOUNT, now=1765380000)
    except ValueError as exc:
        assert str(exc) == "route path is not in the permitted route set"
    else:
        raise AssertionError("unpermitted route should be rejected")


def test_signer_distinguishes_profile_mismatch():
    try:
        validate(VALID_REQUEST, "test-secret-that-is-at-least-32-characters", "another-profile", VALID_ACCOUNT, now=1765380000)
    except ValueError as exc:
        assert str(exc) == "KITT profile does not match the local signer profile"
    else:
        raise AssertionError("profile mismatch should be rejected")


def test_signer_accepts_permitted_route_for_matching_profile():
    signature = validate(VALID_REQUEST, "test-secret-that-is-at-least-32-characters", "default", VALID_ACCOUNT, now=1765380000)

    assert len(signature) == 64
