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
    - Run initial migration (idempotent: CREATE TABLE IF NOT EXISTS)
    """
    cfg.db_path.parent.mkdir(parents=True, exist_ok=True)

    # Connect will create the file if it doesn't exist
    conn = sqlite3.connect(cfg.db_path)
    try:
        conn.execute("PRAGMA foreign_keys = ON;")
        sql = cfg.migration_sql_path.read_text(encoding="utf-8")
        conn.executescript(sql)
        conn.commit()
    finally:
        conn.close()


def get_conn(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn