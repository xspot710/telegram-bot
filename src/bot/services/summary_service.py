from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from ..store.db import get_conn
from ..store.repos.record_repo import DailyRecordEntry, daily_record_entries_for_day


@dataclass(frozen=True)
class DaySummaryRow:
    date: str  # YYYY-MM-DD (local date)
    activity_type_id: str
    seconds: int


@dataclass(frozen=True)
class RangeSummaryRow:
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


def _utc_range_for_local_days_inclusive(start_day: str, end_day: str, tz: str) -> tuple[int, int]:
    """
    inclusive local date range -> UTC [start, end)
    """
    start_utc, _ = _utc_range_for_local_day(start_day, tz)
    _, end_utc_excl = _utc_range_for_local_day(end_day, tz)
    return start_utc, end_utc_excl


def _clamped_sessions_sum_seconds(conn, telegram_user_id: int, start_utc: int, end_utc: int) -> dict[str, int]:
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
    return {str(r["activity_type_id"]): int(r["seconds"] or 0) for r in rows}


def _clamped_breaks_sum_seconds_for_work(conn, telegram_user_id: int, start_utc: int, end_utc: int) -> int:
    """
    Sum break segments (segment_type='break') for sessions where activity_type_id='work',
    clamped to [start_utc,end_utc). NOTE: session_segments.end_ts may be NULL.
    """
    row = conn.execute(
        """
        SELECT
          SUM(
            MAX(0, MIN(COALESCE(seg.end_ts, ?), ?) - MAX(seg.start_ts, ?))
          ) AS seconds
        FROM session_segments seg
        JOIN sessions s ON s.id = seg.session_id
        WHERE s.telegram_user_id = ?
          AND s.activity_type_id = 'work'
          AND seg.segment_type = 'break'
          AND seg.start_ts < ?
          AND COALESCE(seg.end_ts, ?) > ?
          AND s.start_ts < ?
          AND COALESCE(s.end_ts, ?) > ?
        """,
        (
            end_utc, end_utc, start_utc,
            telegram_user_id,
            end_utc, end_utc, start_utc,
            end_utc, end_utc, start_utc,
        ),
    ).fetchone()

    return int((row["seconds"] if row and row["seconds"] is not None else 0) or 0)


def day_summary(db_path: Path, telegram_user_id: int, day_str: str, tz: str) -> list[DaySummaryRow]:
    start_utc, end_utc = _utc_range_for_local_day(day_str, tz)

    conn = get_conn(db_path)
    try:
        totals = _clamped_sessions_sum_seconds(conn, telegram_user_id, start_utc, end_utc)

        # subtract breaks from work
        if "work" in totals:
            break_sec = _clamped_breaks_sum_seconds_for_work(conn, telegram_user_id, start_utc, end_utc)
            totals["work"] = max(0, totals.get("work", 0) - break_sec)

        items = sorted(totals.items(), key=lambda kv: kv[1], reverse=True)
        return [DaySummaryRow(date=day_str, activity_type_id=k, seconds=v) for k, v in items if v > 0]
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


def range_summary(db_path: Path, telegram_user_id: int, start_day: str, end_day: str, tz: str) -> list[RangeSummaryRow]:
    """
    Inclusive local date range summary, grouped by activity_type_id.
    Work time subtracts break segments.
    """
    start_utc, end_utc = _utc_range_for_local_days_inclusive(start_day, end_day, tz)

    conn = get_conn(db_path)
    try:
        totals = _clamped_sessions_sum_seconds(conn, telegram_user_id, start_utc, end_utc)

        if "work" in totals:
            break_sec = _clamped_breaks_sum_seconds_for_work(conn, telegram_user_id, start_utc, end_utc)
            totals["work"] = max(0, totals.get("work", 0) - break_sec)

        items = sorted(totals.items(), key=lambda kv: kv[1], reverse=True)
        return [RangeSummaryRow(activity_type_id=k, seconds=v) for k, v in items if v > 0]
    finally:
        conn.close()


def muscles_in_day(db_path: Path, telegram_user_id: int, day_str: str, tz: str) -> list[str]:
    """
    For the day, return distinct muscle tags for strength sessions overlapping that day.
    """
    start_utc, end_utc = _utc_range_for_local_day(day_str, tz)
    conn = get_conn(db_path)
    try:
        rows = conn.execute(
            """
            SELECT DISTINCT muscle
            FROM (
              SELECT t.tag_value AS muscle
              FROM session_tags t
              JOIN sessions s ON s.id = t.session_id
              WHERE s.telegram_user_id = ?
                AND s.activity_type_id = 'strength'
                AND t.tag_key = 'muscle'
                AND s.start_ts < ?
                AND COALESCE(s.end_ts, ?) > ?

              UNION

              SELECT a.attr_value AS muscle
              FROM session_attributes a
              JOIN sessions s ON s.id = a.session_id
              WHERE s.telegram_user_id = ?
                AND s.activity_type_id = 'strength'
                AND a.attr_key = 'muscle'
                AND s.start_ts < ?
                AND COALESCE(s.end_ts, ?) > ?
            )
            ORDER BY muscle ASC
            """,
            (
                telegram_user_id, end_utc, end_utc, start_utc,
                telegram_user_id, end_utc, end_utc, start_utc,
            ),
        ).fetchall()
        return [str(r["muscle"]) for r in rows]
    finally:
        conn.close()


def daily_records_for_day(db_path: Path, telegram_user_id: int, day_str: str, tz: str) -> list[DailyRecordEntry]:
    start_utc, end_utc = _utc_range_for_local_day(day_str, tz)
    return daily_record_entries_for_day(db_path, telegram_user_id, start_utc, end_utc)
