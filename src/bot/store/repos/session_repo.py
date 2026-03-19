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


@dataclass(frozen=True)
class SessionListRow:
    session_id: int
    activity_type_id: str
    status: str
    start_ts: int
    end_ts: int | None
    parent_session_id: int | None


@dataclass(frozen=True)
class SessionDetail:
    session_id: int
    telegram_user_id: int
    activity_type_id: str
    status: str
    start_ts: int
    end_ts: int | None
    note: str | None
    parent_session_id: int | None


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


def list_sessions_in_range(
    db_path: Path,
    telegram_user_id: int,
    start_utc: int,
    end_utc: int,
) -> list[SessionListRow]:
    conn = get_conn(db_path)
    try:
        rows = conn.execute(
            """
            SELECT id, activity_type_id, status, start_ts, end_ts, parent_session_id
            FROM sessions
            WHERE telegram_user_id = ?
              AND start_ts < ?
              AND COALESCE(end_ts, ?) > ?
            ORDER BY start_ts ASC, id ASC
            """,
            (telegram_user_id, end_utc, end_utc, start_utc),
        ).fetchall()
        return [
            SessionListRow(
                session_id=int(r["id"]),
                activity_type_id=str(r["activity_type_id"]),
                status=str(r["status"]),
                start_ts=int(r["start_ts"]),
                end_ts=int(r["end_ts"]) if r["end_ts"] is not None else None,
                parent_session_id=int(r["parent_session_id"]) if r["parent_session_id"] is not None else None,
            )
            for r in rows
        ]
    finally:
        conn.close()


def get_session_detail(db_path: Path, telegram_user_id: int, session_id: int) -> SessionDetail | None:
    conn = get_conn(db_path)
    try:
        row = conn.execute(
            """
            SELECT id, telegram_user_id, activity_type_id, status, start_ts, end_ts, note, parent_session_id
            FROM sessions
            WHERE id = ?
              AND telegram_user_id = ?
            """,
            (session_id, telegram_user_id),
        ).fetchone()
        if not row:
            return None
        return SessionDetail(
            session_id=int(row["id"]),
            telegram_user_id=int(row["telegram_user_id"]),
            activity_type_id=str(row["activity_type_id"]),
            status=str(row["status"]),
            start_ts=int(row["start_ts"]),
            end_ts=int(row["end_ts"]) if row["end_ts"] is not None else None,
            note=str(row["note"]) if row["note"] is not None else None,
            parent_session_id=int(row["parent_session_id"]) if row["parent_session_id"] is not None else None,
        )
    finally:
        conn.close()


def delete_session_for_user(db_path: Path, telegram_user_id: int, session_id: int) -> bool:
    conn = get_conn(db_path)
    try:
        row = conn.execute(
            "SELECT 1 FROM sessions WHERE id = ? AND telegram_user_id = ?",
            (session_id, telegram_user_id),
        ).fetchone()
        if not row:
            return False
        conn.execute("UPDATE sessions SET parent_session_id = NULL WHERE parent_session_id = ?", (session_id,))
        conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
        conn.commit()
        return True
    finally:
        conn.close()


def list_all_session_details(db_path: Path) -> list[SessionDetail]:
    conn = get_conn(db_path)
    try:
        rows = conn.execute(
            """
            SELECT id, telegram_user_id, activity_type_id, status, start_ts, end_ts, note, parent_session_id
            FROM sessions
            ORDER BY telegram_user_id ASC, start_ts ASC, id ASC
            """
        ).fetchall()
        return [
            SessionDetail(
                session_id=int(r["id"]),
                telegram_user_id=int(r["telegram_user_id"]),
                activity_type_id=str(r["activity_type_id"]),
                status=str(r["status"]),
                start_ts=int(r["start_ts"]),
                end_ts=int(r["end_ts"]) if r["end_ts"] is not None else None,
                note=str(r["note"]) if r["note"] is not None else None,
                parent_session_id=int(r["parent_session_id"]) if r["parent_session_id"] is not None else None,
            )
            for r in rows
        ]
    finally:
        conn.close()
