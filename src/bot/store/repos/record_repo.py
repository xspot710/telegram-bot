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
    record_ts: int


@dataclass(frozen=True)
class DailyRecordEntry:
    record_id: int
    telegram_user_id: int
    record_key: str
    record_value: str
    record_ts: int


def insert_daily_record(db_path: Path, draft: DailyRecordDraft) -> int:
    now_ts = int(datetime.now(timezone.utc).timestamp())
    conn = get_conn(db_path)
    try:
        cur = conn.execute(
            """
            INSERT INTO daily_record_events (telegram_user_id, record_key, record_value, record_ts, created_at_ts)
            VALUES (?, ?, ?, ?, ?)
            """,
            (draft.telegram_user_id, draft.record_key, draft.record_value, draft.record_ts, now_ts),
        )
        conn.commit()
        return int(cur.lastrowid)
    finally:
        conn.close()


def local_today_str(tz: str) -> str:
    return datetime.now(ZoneInfo(tz)).date().isoformat()


def local_now_utc_ts(tz: str) -> int:
    return int(datetime.now(ZoneInfo(tz)).astimezone(timezone.utc).timestamp())


def daily_record_entries_for_day(db_path: Path, telegram_user_id: int, start_utc: int, end_utc: int) -> list[DailyRecordEntry]:
    conn = get_conn(db_path)
    try:
        rows = conn.execute(
            """
            SELECT id, telegram_user_id, record_key, record_value, record_ts
            FROM daily_record_events
            WHERE telegram_user_id = ?
              AND record_ts >= ?
              AND record_ts < ?
            ORDER BY record_ts ASC, id ASC
            """,
            (telegram_user_id, start_utc, end_utc),
        ).fetchall()
        return [
            DailyRecordEntry(
                record_id=int(r["id"]),
                telegram_user_id=int(r["telegram_user_id"]),
                record_key=str(r["record_key"]),
                record_value=str(r["record_value"]),
                record_ts=int(r["record_ts"]),
            )
            for r in rows
        ]
    finally:
        conn.close()


def list_all_daily_record_entries(db_path: Path) -> list[DailyRecordEntry]:
    conn = get_conn(db_path)
    try:
        rows = conn.execute(
            """
            SELECT id, telegram_user_id, record_key, record_value, record_ts
            FROM daily_record_events
            ORDER BY telegram_user_id ASC, record_ts ASC, id ASC
            """
        ).fetchall()
        return [
            DailyRecordEntry(
                record_id=int(r["id"]),
                telegram_user_id=int(r["telegram_user_id"]),
                record_key=str(r["record_key"]),
                record_value=str(r["record_value"]),
                record_ts=int(r["record_ts"]),
            )
            for r in rows
        ]
    finally:
        conn.close()
