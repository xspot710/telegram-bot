from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from ..store.db import get_conn


@dataclass(frozen=True)
class WorkSessionRow:
    session_id: int
    start_ts: int
    end_ts: int


@dataclass(frozen=True)
class BreakRow:
    session_id: int
    start_ts: int
    end_ts: int


def fetch_work_sessions(db_path: Path, telegram_user_id: int, start_utc: int, end_utc: int) -> list[WorkSessionRow]:
    conn = get_conn(db_path)
    try:
        rows = conn.execute(
            """
            SELECT id, start_ts, COALESCE(end_ts, ?) AS end_ts
            FROM sessions
            WHERE telegram_user_id = ?
              AND activity_type_id = 'work'
              AND start_ts < ?
              AND COALESCE(end_ts, ?) > ?
            ORDER BY start_ts ASC
            """,
            (end_utc, telegram_user_id, end_utc, end_utc, start_utc),
        ).fetchall()

        out: list[WorkSessionRow] = []
        for r in rows:
            out.append(WorkSessionRow(session_id=int(r["id"]), start_ts=int(r["start_ts"]), end_ts=int(r["end_ts"])))
        return out
    finally:
        conn.close()


def fetch_breaks_for_sessions(db_path: Path, session_ids: list[int]) -> list[BreakRow]:
    if not session_ids:
        return []
    placeholders = ",".join(["?"] * len(session_ids))
    conn = get_conn(db_path)
    try:
        rows = conn.execute(
            f"""
            SELECT session_id, start_ts, end_ts
            FROM session_segments
            WHERE segment_type = 'break'
              AND session_id IN ({placeholders})
            ORDER BY session_id ASC, start_ts ASC
            """,
            session_ids,
        ).fetchall()
        return [BreakRow(session_id=int(r["session_id"]), start_ts=int(r["start_ts"]), end_ts=int(r["end_ts"])) for r in rows]
    finally:
        conn.close()
