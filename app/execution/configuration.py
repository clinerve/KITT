SUPPORTED_SYMBOLS = frozenset({
    "EURUSD",
    "XAUUSD",
})

SUPPORTED_TIMEFRAMES = frozenset({
    "M1",
    "M5",
    "M15",
    "M30",
    "H1",
    "H4",
    "D1",
    "W1",
})

SUPPORTED_ORDER_SIDES = frozenset({
    "long",
    "short",
})

SUPPORTED_ORDER_TYPES = frozenset({
    "market",
})

ORDER_STATUSES = frozenset({
    "pending",
    "filled",
    "rejected",
    "cancelled",
})

POSITION_STATUSES = frozenset({
    "open",
    "closed",
})

SIMULATION_MODE = "historical_paper"

PAPER_SIMULATION_ENABLED = True

LIVE_EXECUTION_ENABLED = False

EXECUTION_ENGINE_VERSION = "1.0.0"
