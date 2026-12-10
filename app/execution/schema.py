from app.db.database import get_connection


def initialize_execution_schema() -> bool:
    with get_connection() as connection:

        connection.executescript("""
        CREATE TABLE IF NOT EXISTS execution_orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,

            client_order_id TEXT NOT NULL UNIQUE,

            symbol TEXT NOT NULL,
            timeframe TEXT NOT NULL,

            side TEXT NOT NULL
                CHECK(side IN ('long', 'short')),

            order_type TEXT NOT NULL
                CHECK(order_type = 'market'),

            quantity REAL NOT NULL
                CHECK(quantity > 0),

            source TEXT,

            stop_loss REAL,
            take_profit REAL,

            status TEXT NOT NULL DEFAULT 'pending'
                CHECK(status IN (
                    'pending',
                    'filled',
                    'rejected',
                    'cancelled'
                )),

            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );


        CREATE TABLE IF NOT EXISTS execution_fills (
            id INTEGER PRIMARY KEY AUTOINCREMENT,

            order_id INTEGER NOT NULL UNIQUE,

            fill_price REAL NOT NULL
                CHECK(fill_price > 0),

            quantity REAL NOT NULL
                CHECK(quantity > 0),

            spread REAL NOT NULL DEFAULT 0
                CHECK(spread >= 0),

            slippage REAL NOT NULL DEFAULT 0
                CHECK(slippage >= 0),

            candle_timestamp TEXT NOT NULL,

            created_at TEXT NOT NULL,

            FOREIGN KEY(order_id)
                REFERENCES execution_orders(id)
                ON DELETE RESTRICT
        );


        CREATE TABLE IF NOT EXISTS execution_positions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,

            order_id INTEGER NOT NULL UNIQUE,

            symbol TEXT NOT NULL,
            timeframe TEXT NOT NULL,

            side TEXT NOT NULL
                CHECK(side IN ('long', 'short')),

            quantity REAL NOT NULL
                CHECK(quantity > 0),

            entry_price REAL NOT NULL
                CHECK(entry_price > 0),

            stop_loss REAL,
            take_profit REAL,

            status TEXT NOT NULL DEFAULT 'open'
                CHECK(status IN ('open', 'closed')),

            opened_at TEXT NOT NULL,
            closed_at TEXT,

            FOREIGN KEY(order_id)
                REFERENCES execution_orders(id)
                ON DELETE RESTRICT
        );


        CREATE TABLE IF NOT EXISTS execution_trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,

            position_id INTEGER NOT NULL UNIQUE,

            symbol TEXT NOT NULL,
            timeframe TEXT NOT NULL,
            side TEXT NOT NULL,

            quantity REAL NOT NULL
                CHECK(quantity > 0),

            entry_price REAL NOT NULL
                CHECK(entry_price > 0),

            exit_price REAL NOT NULL
                CHECK(exit_price > 0),

            gross_pnl REAL NOT NULL,
            costs REAL NOT NULL DEFAULT 0,
            net_pnl REAL NOT NULL,

            exit_reason TEXT NOT NULL,

            opened_at TEXT NOT NULL,
            closed_at TEXT NOT NULL,

            FOREIGN KEY(position_id)
                REFERENCES execution_positions(id)
                ON DELETE RESTRICT
        );


        CREATE INDEX IF NOT EXISTS
            idx_execution_orders_status
        ON execution_orders(status);


        CREATE INDEX IF NOT EXISTS
            idx_execution_orders_symbol
        ON execution_orders(symbol, timeframe);


        CREATE INDEX IF NOT EXISTS
            idx_execution_fills_order
        ON execution_fills(order_id);


        CREATE INDEX IF NOT EXISTS
            idx_execution_positions_status
        ON execution_positions(status);


        CREATE INDEX IF NOT EXISTS
            idx_execution_positions_symbol
        ON execution_positions(symbol, timeframe);


        CREATE INDEX IF NOT EXISTS
            idx_execution_trades_closed_at
        ON execution_trades(closed_at);


        CREATE TABLE IF NOT EXISTS execution_schema_version (
            version INTEGER PRIMARY KEY,
            applied_at TEXT NOT NULL
        );
        """)

    return True
