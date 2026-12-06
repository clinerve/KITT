import pytest
from pydantic import ValidationError

from app.api.setup_routes import SetupTransitionRequest


def test_transition_request_accepts_valid_payload():
    payload = SetupTransitionRequest(
        status="ACTIVE",
        reason="Research conditions remain valid.",
    )

    assert payload.status == "ACTIVE"
    assert payload.reason == "Research conditions remain valid."


def test_transition_request_rejects_short_status():
    with pytest.raises(ValidationError):
        SetupTransitionRequest(
            status="",
            reason="Valid transition reason.",
        )


def test_transition_request_rejects_short_reason():
    with pytest.raises(ValidationError):
        SetupTransitionRequest(
            status="ACTIVE",
            reason="No",
        )


def test_transition_request_rejects_excessive_reason():
    with pytest.raises(ValidationError):
        SetupTransitionRequest(
            status="ACTIVE",
            reason="x" * 501,
        )