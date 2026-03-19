from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from ..db import get_conn


@dataclass(frozen=True)
class SegmentDraft:
    session_id: int
    segment_type: str
    start_ts: int
    end_ts: Optional[int]
    note: Optional[str] = None


def insert_segments(db_path: Path, segments: list[SegmentDraft]) -> None:
    if not segments:
        return
    conn = get_conn(db_path)
    try:
        conn.executemany(
            """
            INSERT INTO session_segments (session_id, segment_type, start_ts, end_ts, note)
            VALUES (?, ?, ?, ?, ?)
            """,
            [(s.session_id, s.segment_type, s.start_ts, s.end_ts, s.note) for s in segments],
        )
        conn.commit()
    finally:
        conn.close()


def replace_segments(db_path: Path, session_id: int, segments: list[SegmentDraft]) -> None:
    conn = get_conn(db_path)
    try:
        conn.execute("DELETE FROM session_segments WHERE session_id = ?", (session_id,))
        if segments:
            conn.executemany(
                """
                INSERT INTO session_segments (session_id, segment_type, start_ts, end_ts, note)
                VALUES (?, ?, ?, ?, ?)
                """,
                [(s.session_id, s.segment_type, s.start_ts, s.end_ts, s.note) for s in segments],
            )
        conn.commit()
    finally:
        conn.close()


def list_segments_for_session(db_path: Path, session_id: int) -> list[SegmentDraft]:
    conn = get_conn(db_path)
    try:
        rows = conn.execute(
            """
            SELECT session_id, segment_type, start_ts, end_ts, note
            FROM session_segments
            WHERE session_id = ?
            ORDER BY start_ts ASC, id ASC
            """,
            (session_id,),
        ).fetchall()
        return [
            SegmentDraft(
                session_id=int(r["session_id"]),
                segment_type=str(r["segment_type"]),
                start_ts=int(r["start_ts"]),
                end_ts=int(r["end_ts"]) if r["end_ts"] is not None else None,
                note=str(r["note"]) if r["note"] is not None else None,
            )
            for r in rows
        ]
    finally:
        conn.close()
