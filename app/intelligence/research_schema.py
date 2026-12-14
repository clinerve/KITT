from app.db.database import get_connection


def initialize_research_schema() -> None:
    with get_connection() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS strategy_candidates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                candidate_id TEXT UNIQUE,
                name TEXT NOT NULL,
                description TEXT,
                base_version TEXT NOT NULL,
                symbol TEXT NOT NULL,
                timeframe TEXT NOT NULL,
                parameters_json TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'draft',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS strategy_research_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                candidate_id INTEGER,
                run_type TEXT NOT NULL,
                symbol TEXT NOT NULL,
                timeframe TEXT NOT NULL,
                dataset_fingerprint TEXT NOT NULL,
                period_start TEXT NOT NULL,
                period_end TEXT NOT NULL,
                trade_ids_json TEXT NOT NULL,
                trade_results_json TEXT NOT NULL,
                observations INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (candidate_id)
                    REFERENCES strategy_candidates(id)
            );

            CREATE TABLE IF NOT EXISTS strategy_research_comparisons (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                candidate_id INTEGER NOT NULL,
                baseline_run_id INTEGER NOT NULL,
                candidate_run_id INTEGER NOT NULL,
                result_json TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (candidate_id)
                    REFERENCES strategy_candidates(id),
                FOREIGN KEY (baseline_run_id)
                    REFERENCES strategy_research_runs(id),
                FOREIGN KEY (candidate_run_id)
                    REFERENCES strategy_research_runs(id)
            );

            CREATE INDEX IF NOT EXISTS idx_candidates_status
            ON strategy_candidates(status);

            CREATE INDEX IF NOT EXISTS idx_research_runs_candidate
            ON strategy_research_runs(candidate_id);

            CREATE INDEX IF NOT EXISTS idx_research_runs_dataset
            ON strategy_research_runs(dataset_fingerprint);

            CREATE INDEX IF NOT EXISTS idx_research_comparisons_candidate
            ON strategy_research_comparisons(candidate_id);
            """
        )

        # Newer research-backtest tables use a stable string candidate key.
        # Backfill it from the legacy integer primary key for existing DBs.
        candidate_columns = {
            row["name"]
            for row in conn.execute(
                "PRAGMA table_info(strategy_candidates)"
            ).fetchall()
        }
        if "candidate_id" not in candidate_columns:
            conn.execute(
                "ALTER TABLE strategy_candidates ADD COLUMN candidate_id TEXT"
            )

        # Establish the parent-key uniqueness before touching the parent
        # table. Existing child tables may already reference candidate_id;
        # SQLite rejects parent-row updates until this key is UNIQUE.
        conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS
                idx_strategy_candidates_candidate_id
            ON strategy_candidates(candidate_id)
            """
        )
        conn.execute(
            """
            UPDATE strategy_candidates
            SET candidate_id = CAST(id AS TEXT)
            WHERE candidate_id IS NULL OR candidate_id = ''
            """
        )

        conn.executescript("""
            CREATE TRIGGER IF NOT EXISTS strategy_candidates_set_candidate_id
            AFTER INSERT ON strategy_candidates
            WHEN NEW.candidate_id IS NULL OR NEW.candidate_id = ''
            BEGIN
                UPDATE strategy_candidates
                SET candidate_id = CAST(NEW.id AS TEXT)
                WHERE id = NEW.id;
            END;
        """)