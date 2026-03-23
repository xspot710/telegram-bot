from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import uuid
from zoneinfo import ZoneInfo

from ..db import get_conn
from .sync_tombstone_repo import upsert_tombstone


@dataclass(frozen=True)
class DailyRecordDraft:
    telegram_user_id: int
    record_key: str
    record_value: str
    record_ts: int


@dataclass(frozen=True)
class DailyRecordEntry:
    record_id: int
    sync_id: str
    telegram_user_id: int
    record_key: str
    record_value: str
    record_ts: int
    created_at_ts: int
    updated_at_ts: int


def insert_daily_record(db_path: Path, draft: DailyRecordDraft) -> int:
    now_ts = int(datetime.now(timezone.utc).timestamp())
    sync_id = f"daily-record-event-{uuid.uuid4().hex}"
    conn = get_conn(db_path)
    try:
        cur = conn.execute(
            """
            INSERT INTO daily_record_events (
              telegram_user_id, record_key, record_value, record_ts,
              created_at_ts, updated_at_ts, sync_id
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                draft.telegram_user_id,
                draft.record_key,
                draft.record_value,
                draft.record_ts,
                now_ts,
                now_ts,
                sync_id,
            ),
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
            SELECT id, sync_id, telegram_user_id, record_key, record_value, record_ts, created_at_ts, updated_at_ts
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
                sync_id=str(r["sync_id"]),
                telegram_user_id=int(r["telegram_user_id"]),
                record_key=str(r["record_key"]),
                record_value=str(r["record_value"]),
                record_ts=int(r["record_ts"]),
                created_at_ts=int(r["created_at_ts"]),
                updated_at_ts=int(r["updated_at_ts"]),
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
            SELECT id, sync_id, telegram_user_id, record_key, record_value, record_ts, created_at_ts, updated_at_ts
            FROM daily_record_events
            ORDER BY telegram_user_id ASC, record_ts ASC, id ASC
            """
        ).fetchall()
        return [
            DailyRecordEntry(
                record_id=int(r["id"]),
                sync_id=str(r["sync_id"]),
                telegram_user_id=int(r["telegram_user_id"]),
                record_key=str(r["record_key"]),
                record_value=str(r["record_value"]),
                record_ts=int(r["record_ts"]),
                created_at_ts=int(r["created_at_ts"]),
                updated_at_ts=int(r["updated_at_ts"]),
            )
            for r in rows
        ]
    finally:
        conn.close()


def get_daily_record_by_sync_id(db_path: Path, sync_id: str) -> DailyRecordEntry | None:
    conn = get_conn(db_path)
    try:
        row = conn.execute(
            """
            SELECT id, sync_id, telegram_user_id, record_key, record_value, record_ts, created_at_ts, updated_at_ts
            FROM daily_record_events
            WHERE sync_id = ?
            """,
            (sync_id,),
        ).fetchone()
        if not row:
            return None
        return DailyRecordEntry(
            record_id=int(row["id"]),
            sync_id=str(row["sync_id"]),
            telegram_user_id=int(row["telegram_user_id"]),
            record_key=str(row["record_key"]),
            record_value=str(row["record_value"]),
            record_ts=int(row["record_ts"]),
            created_at_ts=int(row["created_at_ts"]),
            updated_at_ts=int(row["updated_at_ts"]),
        )
    finally:
        conn.close()


def upsert_daily_record_from_sync(
    db_path: Path,
    *,
    sync_id: str,
    telegram_user_id: int,
    record_key: str,
    record_value: str,
    record_ts: int,
    created_at_ts: int,
    updated_at_ts: int,
) -> int:
    conn = get_conn(db_path)
    try:
        row = conn.execute("SELECT id FROM daily_record_events WHERE sync_id = ?", (sync_id,)).fetchone()
        if row:
            conn.execute(
                """
                UPDATE daily_record_events
                SET telegram_user_id = ?,
                    record_key = ?,
                    record_value = ?,
                    record_ts = ?,
                    created_at_ts = ?,
                    updated_at_ts = ?
                WHERE sync_id = ?
                """,
                (
                    telegram_user_id,
                    record_key,
                    record_value,
                    record_ts,
                    created_at_ts,
                    updated_at_ts,
                    sync_id,
                ),
            )
            conn.commit()
            return int(row["id"])

        cur = conn.execute(
            """
            INSERT INTO daily_record_events (
              sync_id, telegram_user_id, record_key, record_value, record_ts,
              created_at_ts, updated_at_ts
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                sync_id,
                telegram_user_id,
                record_key,
                record_value,
                record_ts,
                created_at_ts,
                updated_at_ts,
            ),
        )
        conn.commit()
        return int(cur.lastrowid)
    finally:
        conn.close()


def delete_daily_record_by_sync_id(
    db_path: Path,
    *,
    sync_id: str,
    record_deleted_at_ts: int | None = None,
) -> bool:
    deleted_at_ts = record_deleted_at_ts or int(datetime.now(timezone.utc).timestamp())
    conn = get_conn(db_path)
    try:
        row = conn.execute(
            "SELECT telegram_user_id FROM daily_record_events WHERE sync_id = ?",
            (sync_id,),
        ).fetchone()
        if not row:
            return False
        user_key = str(int(row["telegram_user_id"]))
        conn.execute("DELETE FROM daily_record_events WHERE sync_id = ?", (sync_id,))
        conn.commit()
    finally:
        conn.close()

    upsert_tombstone(
        db_path,
        entity_type="daily_record_event",
        sync_id=sync_id,
        user_key=user_key,
        deleted_at_ts=deleted_at_ts,
    )
    return True
