from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..db import get_conn


@dataclass(frozen=True)
class SessionAttributeDraft:
    session_id: int
    attr_key: str
    attr_value: str


def replace_session_attributes(db_path: Path, session_id: int, attrs: list[SessionAttributeDraft]) -> None:
    conn = get_conn(db_path)
    try:
        conn.execute("DELETE FROM session_attributes WHERE session_id = ?", (session_id,))
        if attrs:
            conn.executemany(
                """
                INSERT INTO session_attributes (session_id, attr_key, attr_value)
                VALUES (?, ?, ?)
                """,
                [(a.session_id, a.attr_key, a.attr_value) for a in attrs],
            )
        conn.commit()
    finally:
        conn.close()
