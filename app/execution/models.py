from typing import NotRequired, TypedDict


class PaperOrderRequest(TypedDict):
    symbol: str
    timeframe: str
    side: str
    quantity: float

    order_type: NotRequired[str]
    source: NotRequired[str | None]
    stop_loss: NotRequired[float | None]
    take_profit: NotRequired[float | None]


class ValidatedPaperOrder(TypedDict):
    symbol: str
    timeframe: str
    side: str
    quantity: float
    order_type: str
    source: str | None
    stop_loss: float | None
    take_profit: float | None
