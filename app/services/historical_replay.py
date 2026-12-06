from app.intelligence.data_access import load_candles
from app.intelligence.historical_replay import build_replay_manifest, build_replay_step


def _load(symbol: str, timeframe: str, source: str | None, limit: int):
    symbol = str(symbol).upper().strip()
    timeframe = str(timeframe).upper().strip()
    limit = int(limit)
    if not 101 <= limit <= 10000:
        raise ValueError("limit must be between 101 and 10000.")
    dataset = load_candles(symbol=symbol, timeframe=timeframe, limit=limit, source=source)
    candles = dataset["candles"]
    resolved_source = dataset["source"]
    if not candles:
        raise ValueError("No historical candles are available for replay.")
    if not resolved_source:
        raise ValueError("A single historical data source must be selected.")
    return symbol, timeframe, resolved_source, candles


def get_historical_replay_manifest(
    symbol: str, timeframe: str, source: str | None = None, limit: int = 5000,
    training_fraction: float = 0.60, validation_fraction: float = 0.20,
    warmup_candles: int = 50,
) -> dict:
    symbol, timeframe, resolved_source, candles = _load(symbol, timeframe, source, limit)
    return build_replay_manifest(
        candles, symbol, timeframe, resolved_source,
        training_fraction=training_fraction,
        validation_fraction=validation_fraction,
        warmup_candles=warmup_candles,
    )


def get_historical_replay_step(
    symbol: str, timeframe: str, source: str, partition: str, cursor: int,
    limit: int = 5000, lookback: int = 100,
) -> dict:
    symbol, timeframe, resolved_source, candles = _load(symbol, timeframe, source, limit)
    manifest = build_replay_manifest(candles, symbol, timeframe, resolved_source)
    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "source": resolved_source,
        "dataset_fingerprint": manifest["dataset_fingerprint"],
        **build_replay_step(candles, manifest, partition, cursor, lookback),
    }
