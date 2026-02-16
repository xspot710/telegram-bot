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