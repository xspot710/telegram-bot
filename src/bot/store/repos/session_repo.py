from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from ..db import get_conn


@dataclass(frozen=True)
class SessionDraft:
    session_id: int | None
    telegram_user_id: int
    activity_type_id: str
    start_ts: int
    end_ts: int | None
    note: str | None
    parent_session_id: int | None = None


def create_session(db_path: Path, draft: SessionDraft) -> int:
    now_ts = int(datetime.now(tz=ZoneInfo("UTC")).timestamp())

    conn = get_conn(db_path)
    try:
        cur = conn.execute(
            """
            INSERT INTO sessions (
              telegram_user_id, activity_type_id, status,
              start_ts, end_ts, note,
              created_at_ts, updated_at_ts, parent_session_id
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                draft.telegram_user_id,
                draft.activity_type_id,
                "active",
                draft.start_ts,
                None,
                None,
                now_ts,
                now_ts,
                draft.parent_session_id,
            ),
        )
        conn.commit()
        return int(cur.lastrowid)
    finally:
        conn.close()


def finalize_session(db_path: Path, draft: SessionDraft) -> None:
    if draft.session_id is None:
        raise ValueError("session_id is required to finalize a session")

    now_ts = int(datetime.now(tz=ZoneInfo("UTC")).timestamp())
    status = "closed" if draft.end_ts is not None else "active"

    conn = get_conn(db_path)
    try:
        conn.execute(
            """
            UPDATE sessions
            SET activity_type_id = ?,
                status = ?,
                start_ts = ?,
                end_ts = ?,
                note = ?,
                parent_session_id = ?,
                updated_at_ts = ?
            WHERE id = ?
            """,
            (
                draft.activity_type_id,
                status,
                draft.start_ts,
                draft.end_ts,
                draft.note,
                draft.parent_session_id,
                now_ts,
                draft.session_id,
            ),
        )
        conn.commit()
    finally:
        conn.close()


def update_session_status(db_path: Path, session_id: int, status: str) -> None:
    now_ts = int(datetime.now(tz=ZoneInfo("UTC")).timestamp())
    conn = get_conn(db_path)
    try:
        conn.execute(
            """
            UPDATE sessions
            SET status = ?, updated_at_ts = ?
            WHERE id = ?
            """,
            (status, now_ts, session_id),
        )
        conn.commit()
    finally:
        conn.close()


def delete_session(db_path: Path, session_id: int) -> None:
    conn = get_conn(db_path)
    try:
        conn.execute("UPDATE sessions SET parent_session_id = NULL WHERE parent_session_id = ?", (session_id,))
        conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
        conn.commit()
    finally:
        conn.close()
