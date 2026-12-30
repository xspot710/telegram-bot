from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class DBConfig:
    db_path: Path
    migration_sql_path: Path


def ensure_db(cfg: DBConfig) -> None:
    """
    - Ensure parent directory exists
    - Create DB file if missing
    - Apply all ordered SQL migrations in the migration directory once
    """
    cfg.db_path.parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(cfg.db_path)
    try:
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
              name TEXT PRIMARY KEY,
              applied_at_ts INTEGER NOT NULL DEFAULT (strftime('%s', 'now'))
            )
            """
        )

        migration_dir = cfg.migration_sql_path.parent
        applied = {
            str(row[0])
            for row in conn.execute("SELECT name FROM schema_migrations ORDER BY name ASC").fetchall()
        }

        for path in sorted(migration_dir.glob("*.sql")):
            if path.name in applied:
                continue
            sql = path.read_text(encoding="utf-8")
            # executescript can commit a pending transaction before running.
            # Start inside the script so a failed migration or ledger insert
            # rolls back both. Migration files must not manage transactions.
            with conn:
                conn.executescript("BEGIN IMMEDIATE;\n" + sql)
                conn.execute("INSERT INTO schema_migrations (name) VALUES (?)", (path.name,))
    finally:
        conn.close()


def get_conn(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn
