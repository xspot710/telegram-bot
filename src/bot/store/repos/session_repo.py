from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from ..db import get_conn


@dataclass(frozen=True)
class SessionDraft:
    telegram_user_id: int
    activity_type_id: str
    start_ts: int
    end_ts: int | None
    note: str | None


def insert_session(db_path: Path, draft: SessionDraft) -> int:
    """
    Write final session into DB.
    Return inserted session id.
    """
    now_ts = int(datetime.now(tz=ZoneInfo("UTC")).timestamp())
    status = "closed" if draft.end_ts is not None else "active"

    conn = get_conn(db_path)
    try:
        cur = conn.execute(
            """
            INSERT INTO sessions (
              telegram_user_id, activity_type_id, status,
              start_ts, end_ts, note,
              created_at_ts, updated_at_ts
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                draft.telegram_user_id,
                draft.activity_type_id,
                status,
                draft.start_ts,
                draft.end_ts,
                draft.note,
                now_ts,
                now_ts,
            ),
        )
        conn.commit()
        return int(cur.lastrowid)
    finally:
        conn.close()