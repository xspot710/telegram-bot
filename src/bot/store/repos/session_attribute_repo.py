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


def list_session_attributes(db_path: Path, session_id: int) -> list[SessionAttributeDraft]:
    conn = get_conn(db_path)
    try:
        rows = conn.execute(
            """
            SELECT session_id, attr_key, attr_value
            FROM session_attributes
            WHERE session_id = ?
            ORDER BY attr_key ASC, attr_value ASC, id ASC
            """,
            (session_id,),
        ).fetchall()
        return [
            SessionAttributeDraft(
                session_id=int(r["session_id"]),
                attr_key=str(r["attr_key"]),
                attr_value=str(r["attr_value"]),
            )
            for r in rows
        ]
    finally:
        conn.close()
