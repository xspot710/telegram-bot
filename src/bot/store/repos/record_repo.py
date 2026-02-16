from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from ..db import get_conn


@dataclass(frozen=True)
class DailyRecordDraft:
    telegram_user_id: int
    record_key: str
    record_value: str
    record_date: str  # YYYY-MM-DD (local date)


def upsert_daily_record(db_path: Path, draft: DailyRecordDraft) -> None:
    now_ts = int(datetime.now(timezone.utc).timestamp())
    conn = get_conn(db_path)
    try:
        conn.execute(
            """
            INSERT INTO daily_records (telegram_user_id, record_key, record_value, record_date, created_at_ts)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(telegram_user_id, record_key, record_date)
            DO UPDATE SET record_value=excluded.record_value
            """,
            (draft.telegram_user_id, draft.record_key, draft.record_value, draft.record_date, now_ts),
        )
        conn.commit()
    finally:
        conn.close()


def local_today_str(tz: str) -> str:
    return datetime.now(ZoneInfo(tz)).date().isoformat()