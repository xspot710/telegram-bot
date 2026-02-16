from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from ..store.db import get_conn


@dataclass(frozen=True)
class DaySummaryRow:
    date: str                # YYYY-MM-DD (local date)
    activity_type_id: str
    seconds: int


def _utc_range_for_local_day(day_str: str, tz: str) -> tuple[int, int]:
    # local day start/end -> UTC ts range [start, end)
    local_tz = ZoneInfo(tz)
    y, m, d = map(int, day_str.split("-"))
    start_local = datetime(y, m, d, 0, 0, tzinfo=local_tz)
    end_local = start_local + timedelta(days=1)
    start_utc = int(start_local.astimezone(timezone.utc).timestamp())
    end_utc = int(end_local.astimezone(timezone.utc).timestamp())
    return start_utc, end_utc


def day_summary(db_path: Path, telegram_user_id: int, day_str: str, tz: str) -> list[DaySummaryRow]:
    start_utc, end_utc = _utc_range_for_local_day(day_str, tz)

    conn = get_conn(db_path)
    try:
        # sessions fully/partially inside day: clamp to [start_utc, end_utc]
        rows = conn.execute(
            """
            SELECT activity_type_id,
                   SUM(
                     MAX(0, MIN(COALESCE(end_ts, ?), ?) - MAX(start_ts, ?))
                   ) AS seconds
            FROM sessions
            WHERE telegram_user_id = ?
              AND start_ts < ?
              AND COALESCE(end_ts, ?) > ?
            GROUP BY activity_type_id
            ORDER BY seconds DESC
            """,
            (end_utc, end_utc, start_utc, telegram_user_id, end_utc, end_utc, start_utc),
        ).fetchall()

        return [DaySummaryRow(date=day_str, activity_type_id=r["activity_type_id"], seconds=int(r["seconds"] or 0)) for r in rows]
    finally:
        conn.close()


def last_n_days_summary(db_path: Path, telegram_user_id: int, days: int, tz: str) -> list[DaySummaryRow]:
    local_tz = ZoneInfo(tz)
    today = datetime.now(local_tz).date()
    out: list[DaySummaryRow] = []
    for i in range(days):
        day = (today - timedelta(days=i)).isoformat()
        out.extend(day_summary(db_path, telegram_user_id, day, tz))
    return out