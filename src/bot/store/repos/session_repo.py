from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import random
import string
import uuid
from zoneinfo import ZoneInfo

from ..db import get_conn
from .sync_tombstone_repo import upsert_tombstone


_OVERFLOW_ALPHABET = string.ascii_uppercase + string.digits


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
    session_code: str
    sync_id: str
    activity_type_id: str
    status: str
    start_ts: int
    end_ts: int | None
    parent_session_id: int | None


@dataclass(frozen=True)
class SessionDetail:
    session_id: int
    session_code: str
    sync_id: str
    telegram_user_id: int
    activity_type_id: str
    status: str
    start_ts: int
    end_ts: int | None
    note: str | None
    parent_session_id: int | None
    created_at_ts: int
    updated_at_ts: int


def _now_ts() -> int:
    return int(datetime.now(tz=ZoneInfo("UTC")).timestamp())


def _user_timezone(conn, telegram_user_id: int) -> str:
    row = conn.execute(
        "SELECT timezone FROM users WHERE telegram_user_id = ?",
        (telegram_user_id,),
    ).fetchone()
    return str(row["timezone"]) if row and row["timezone"] else "UTC"


def _day_prefix(start_ts: int, tz_name: str) -> str:
    return datetime.fromtimestamp(start_ts, tz=ZoneInfo("UTC")).astimezone(ZoneInfo(tz_name)).strftime("%y%m%d")


def _overflow_code(index: int) -> str:
    # 100 -> A0, 101 -> A1 ... then B0... If exhausted, fall back to random.
    value = index - 100
    base = len(_OVERFLOW_ALPHABET)
    if value < base * base:
        first = _OVERFLOW_ALPHABET[value // base]
        second = _OVERFLOW_ALPHABET[value % base]
        return f"{first}{second}"
    return ""


def _random_suffix(existing: set[str]) -> str:
    rng = random.SystemRandom()
    while True:
        suffix = "".join(rng.choice(_OVERFLOW_ALPHABET) for _ in range(3))
        if suffix not in existing:
            return suffix


def _generate_session_code(conn, telegram_user_id: int, start_ts: int) -> str:
    tz_name = _user_timezone(conn, telegram_user_id)
    prefix = _day_prefix(start_ts, tz_name)
    rows = conn.execute(
        "SELECT session_code FROM sessions WHERE session_code LIKE ? ORDER BY session_code ASC",
        (f"{prefix}-%",),
    ).fetchall()
    existing = {str(r["session_code"]) for r in rows if r["session_code"]}

    for index in range(1, 100):
        candidate = f"{prefix}-{index:02d}"
        if candidate not in existing:
            return candidate

    index = 100
    while True:
        suffix = _overflow_code(index)
        if not suffix:
            break
        candidate = f"{prefix}-{suffix}"
        if candidate not in existing:
            return candidate
        index += 1

    return f"{prefix}-{_random_suffix(existing)}"


def _ensure_session_code(conn, session_id: int, telegram_user_id: int, start_ts: int) -> str:
    row = conn.execute("SELECT session_code FROM sessions WHERE id = ?", (session_id,)).fetchone()
    expected_prefix = _day_prefix(start_ts, _user_timezone(conn, telegram_user_id))
    if row and row["session_code"]:
        current = str(row["session_code"])
        if current.startswith(f"{expected_prefix}-"):
            return current
    session_code = _generate_session_code(conn, telegram_user_id, start_ts)
    conn.execute("UPDATE sessions SET session_code = ? WHERE id = ?", (session_code, session_id))
    return session_code


def backfill_session_codes(db_path: Path) -> None:
    conn = get_conn(db_path)
    try:
        rows = conn.execute(
            """
            SELECT id, telegram_user_id, start_ts
            FROM sessions
            WHERE session_code IS NULL OR session_code = ''
            ORDER BY start_ts ASC, id ASC
            """
        ).fetchall()
        for row in rows:
            _ensure_session_code(
                conn,
                session_id=int(row["id"]),
                telegram_user_id=int(row["telegram_user_id"]),
                start_ts=int(row["start_ts"]),
            )
        conn.commit()
    finally:
        conn.close()


def create_session(db_path: Path, draft: SessionDraft) -> int:
    now_ts = _now_ts()
    sync_id = f"session-{uuid.uuid4().hex}"

    conn = get_conn(db_path)
    try:
        cur = conn.execute(
            """
            INSERT INTO sessions (
              telegram_user_id, activity_type_id, status,
              start_ts, end_ts, note,
              created_at_ts, updated_at_ts, parent_session_id, sync_id, session_code
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                sync_id,
                None,
            ),
        )
        session_id = int(cur.lastrowid)
        _ensure_session_code(conn, session_id, draft.telegram_user_id, draft.start_ts)
        conn.commit()
        return session_id
    finally:
        conn.close()


def finalize_session(db_path: Path, draft: SessionDraft) -> None:
    if draft.session_id is None:
        raise ValueError("session_id is required to finalize a session")

    now_ts = _now_ts()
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
        row = conn.execute(
            "SELECT telegram_user_id, start_ts FROM sessions WHERE id = ?",
            (draft.session_id,),
        ).fetchone()
        if row:
            _ensure_session_code(
                conn,
                session_id=draft.session_id,
                telegram_user_id=int(row["telegram_user_id"]),
                start_ts=int(row["start_ts"]),
            )
        conn.commit()
    finally:
        conn.close()


def update_session_status(db_path: Path, session_id: int, status: str) -> None:
    now_ts = _now_ts()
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
    _delete_session_internal(db_path, session_id=session_id, record_tombstone=True)


def list_sessions_in_range(
    db_path: Path,
    telegram_user_id: int,
    start_utc: int,
    end_utc: int,
) -> list[SessionListRow]:
    backfill_session_codes(db_path)
    conn = get_conn(db_path)
    try:
        rows = conn.execute(
            """
            SELECT id, session_code, sync_id, activity_type_id, status, start_ts, end_ts, parent_session_id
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
                session_code=str(r["session_code"]),
                sync_id=str(r["sync_id"]),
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


def _detail_from_row(row) -> SessionDetail:
    return SessionDetail(
        session_id=int(row["id"]),
        session_code=str(row["session_code"]),
        sync_id=str(row["sync_id"]),
        telegram_user_id=int(row["telegram_user_id"]),
        activity_type_id=str(row["activity_type_id"]),
        status=str(row["status"]),
        start_ts=int(row["start_ts"]),
        end_ts=int(row["end_ts"]) if row["end_ts"] is not None else None,
        note=str(row["note"]) if row["note"] is not None else None,
        parent_session_id=int(row["parent_session_id"]) if row["parent_session_id"] is not None else None,
        created_at_ts=int(row["created_at_ts"]),
        updated_at_ts=int(row["updated_at_ts"]),
    )


def get_session_detail(db_path: Path, telegram_user_id: int, session_id: int) -> SessionDetail | None:
    backfill_session_codes(db_path)
    conn = get_conn(db_path)
    try:
        row = conn.execute(
            """
            SELECT id, session_code, sync_id, telegram_user_id, activity_type_id, status, start_ts, end_ts, note,
                   parent_session_id, created_at_ts, updated_at_ts
            FROM sessions
            WHERE id = ?
              AND telegram_user_id = ?
            """,
            (session_id, telegram_user_id),
        ).fetchone()
        if not row:
            return None
        return _detail_from_row(row)
    finally:
        conn.close()


def get_session_detail_by_code(db_path: Path, telegram_user_id: int, session_code: str) -> SessionDetail | None:
    backfill_session_codes(db_path)
    conn = get_conn(db_path)
    try:
        row = conn.execute(
            """
            SELECT id, session_code, sync_id, telegram_user_id, activity_type_id, status, start_ts, end_ts, note,
                   parent_session_id, created_at_ts, updated_at_ts
            FROM sessions
            WHERE session_code = ?
              AND telegram_user_id = ?
            """,
            (session_code, telegram_user_id),
        ).fetchone()
        if not row:
            return None
        return _detail_from_row(row)
    finally:
        conn.close()


def get_session_code(db_path: Path, session_id: int) -> str | None:
    backfill_session_codes(db_path)
    conn = get_conn(db_path)
    try:
        row = conn.execute("SELECT session_code FROM sessions WHERE id = ?", (session_id,)).fetchone()
        return str(row["session_code"]) if row and row["session_code"] else None
    finally:
        conn.close()


def resolve_session_detail_for_user(db_path: Path, telegram_user_id: int, identifier: str) -> SessionDetail | None:
    text = identifier.strip()
    detail = get_session_detail_by_code(db_path, telegram_user_id, text)
    if detail:
        return detail
    try:
        return get_session_detail(db_path, telegram_user_id, int(text))
    except Exception:
        return None


def delete_session_for_user(db_path: Path, telegram_user_id: int, session_id: int) -> bool:
    conn = get_conn(db_path)
    try:
        row = conn.execute(
            "SELECT 1 FROM sessions WHERE id = ? AND telegram_user_id = ?",
            (session_id, telegram_user_id),
        ).fetchone()
        if not row:
            return False
    finally:
        conn.close()

    _delete_session_internal(db_path, session_id=session_id, record_tombstone=True)
    return True


def delete_session_for_user_by_identifier(db_path: Path, telegram_user_id: int, identifier: str) -> SessionDetail | None:
    detail = resolve_session_detail_for_user(db_path, telegram_user_id, identifier)
    if not detail:
        return None
    _delete_session_internal(db_path, session_id=detail.session_id, record_tombstone=True)
    return detail


def list_all_session_details(db_path: Path) -> list[SessionDetail]:
    backfill_session_codes(db_path)
    conn = get_conn(db_path)
    try:
        rows = conn.execute(
            """
            SELECT id, session_code, sync_id, telegram_user_id, activity_type_id, status, start_ts, end_ts, note,
                   parent_session_id, created_at_ts, updated_at_ts
            FROM sessions
            ORDER BY telegram_user_id ASC, start_ts ASC, id ASC
            """
        ).fetchall()
        return [_detail_from_row(r) for r in rows]
    finally:
        conn.close()


def get_session_detail_by_sync_id(db_path: Path, sync_id: str) -> SessionDetail | None:
    backfill_session_codes(db_path)
    conn = get_conn(db_path)
    try:
        row = conn.execute(
            """
            SELECT id, session_code, sync_id, telegram_user_id, activity_type_id, status, start_ts, end_ts, note,
                   parent_session_id, created_at_ts, updated_at_ts
            FROM sessions
            WHERE sync_id = ?
            """,
            (sync_id,),
        ).fetchone()
        if not row:
            return None
        return _detail_from_row(row)
    finally:
        conn.close()


def upsert_session_from_sync(
    db_path: Path,
    *,
    sync_id: str,
    session_code: str | None,
    telegram_user_id: int,
    activity_type_id: str,
    status: str,
    start_ts: int,
    end_ts: int | None,
    note: str | None,
    created_at_ts: int,
    updated_at_ts: int,
) -> int:
    conn = get_conn(db_path)
    try:
        row = conn.execute("SELECT id FROM sessions WHERE sync_id = ?", (sync_id,)).fetchone()
        if row:
            conn.execute(
                """
                UPDATE sessions
                SET session_code = COALESCE(?, session_code),
                    telegram_user_id = ?,
                    activity_type_id = ?,
                    status = ?,
                    start_ts = ?,
                    end_ts = ?,
                    note = ?,
                    created_at_ts = ?,
                    updated_at_ts = ?
                WHERE sync_id = ?
                """,
                (
                    session_code,
                    telegram_user_id,
                    activity_type_id,
                    status,
                    start_ts,
                    end_ts,
                    note,
                    created_at_ts,
                    updated_at_ts,
                    sync_id,
                ),
            )
            session_id = int(row["id"])
            _ensure_session_code(conn, session_id, telegram_user_id, start_ts)
            conn.commit()
            return session_id

        cur = conn.execute(
            """
            INSERT INTO sessions (
              session_code, sync_id, telegram_user_id, activity_type_id, status,
              start_ts, end_ts, note, created_at_ts, updated_at_ts, parent_session_id
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
            """,
            (
                session_code,
                sync_id,
                telegram_user_id,
                activity_type_id,
                status,
                start_ts,
                end_ts,
                note,
                created_at_ts,
                updated_at_ts,
            ),
        )
        session_id = int(cur.lastrowid)
        _ensure_session_code(conn, session_id, telegram_user_id, start_ts)
        conn.commit()
        return session_id
    finally:
        conn.close()


def set_session_parent_by_sync_id(
    db_path: Path,
    *,
    sync_id: str,
    parent_sync_id: str | None,
) -> None:
    conn = get_conn(db_path)
    try:
        parent_session_id = None
        if parent_sync_id is not None:
            row = conn.execute("SELECT id FROM sessions WHERE sync_id = ?", (parent_sync_id,)).fetchone()
            if row:
                parent_session_id = int(row["id"])
        conn.execute(
            "UPDATE sessions SET parent_session_id = ? WHERE sync_id = ?",
            (parent_session_id, sync_id),
        )
        conn.commit()
    finally:
        conn.close()


def delete_session_by_sync_id(
    db_path: Path,
    *,
    sync_id: str,
    record_deleted_at_ts: int | None = None,
) -> bool:
    detail = get_session_detail_by_sync_id(db_path, sync_id)
    if not detail:
        return False
    _delete_session_internal(
        db_path,
        session_id=detail.session_id,
        record_tombstone=True,
        deleted_at_ts=record_deleted_at_ts,
    )
    return True


def _delete_session_internal(
    db_path: Path,
    *,
    session_id: int,
    record_tombstone: bool,
    deleted_at_ts: int | None = None,
) -> None:
    tombstone_detail: tuple[str, str] | None = None
    if record_tombstone:
        conn = get_conn(db_path)
        try:
            row = conn.execute(
                "SELECT sync_id, telegram_user_id FROM sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
            if row:
                tombstone_detail = (str(row["sync_id"]), str(int(row["telegram_user_id"])))
        finally:
            conn.close()

    conn = get_conn(db_path)
    try:
        conn.execute("UPDATE sessions SET parent_session_id = NULL WHERE parent_session_id = ?", (session_id,))
        conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
        conn.commit()
    finally:
        conn.close()

    if record_tombstone and tombstone_detail is not None:
        upsert_tombstone(
            db_path,
            entity_type="session",
            sync_id=tombstone_detail[0],
            user_key=tombstone_detail[1],
            deleted_at_ts=deleted_at_ts or _now_ts(),
        )
