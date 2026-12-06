from datetime import datetime, timezone


def get_system_health():
    return {
        "system": "KITT",
        "status": "healthy",
        "mode": "paper",
        "timestamp": datetime.now(
            timezone.utc
        ).isoformat()
    }
