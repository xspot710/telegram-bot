from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional
from datetime import datetime
from zoneinfo import ZoneInfo

from ..db import get_conn


@dataclass(frozen=True)
class User:
    telegram_user_id: int
    timezone: str


def ensure_user(db_path: Path, telegram_user_id: int, timezone: str) -> User:
    now_ts = int(datetime.now(tz=ZoneInfo("UTC")).timestamp())
    conn = get_conn(db_path)
    try:
        conn.execute(
            """
            INSERT INTO users (telegram_user_id, timezone, created_at_ts)
            VALUES (?, ?, ?)
            ON CONFLICT(telegram_user_id) DO UPDATE SET timezone=excluded.timezone
            """,
            (telegram_user_id, timezone, now_ts),
        )
        conn.commit()
        return User(telegram_user_id=telegram_user_id, timezone=timezone)
    finally:
        conn.close()