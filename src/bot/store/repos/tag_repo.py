from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..db import get_conn


@dataclass(frozen=True)
class TagDraft:
    session_id: int
    tag_key: str
    tag_value: str


def insert_tags(db_path: Path, tags: list[TagDraft]) -> None:
    if not tags:
        return
    conn = get_conn(db_path)
    try:
        conn.executemany(
            """
            INSERT INTO session_tags (session_id, tag_key, tag_value)
            VALUES (?, ?, ?)
            """,
            [(t.session_id, t.tag_key, t.tag_value) for t in tags],
        )
        conn.commit()
    finally:
        conn.close()


def replace_tags(db_path: Path, session_id: int, tags: list[TagDraft]) -> None:
    conn = get_conn(db_path)
    try:
        conn.execute("DELETE FROM session_tags WHERE session_id = ?", (session_id,))
        if tags:
            conn.executemany(
                """
                INSERT INTO session_tags (session_id, tag_key, tag_value)
                VALUES (?, ?, ?)
                """,
                [(t.session_id, t.tag_key, t.tag_value) for t in tags],
            )
        conn.commit()
    finally:
        conn.close()


def list_tags_for_session(db_path: Path, session_id: int) -> list[TagDraft]:
    conn = get_conn(db_path)
    try:
        rows = conn.execute(
            """
            SELECT session_id, tag_key, tag_value
            FROM session_tags
            WHERE session_id = ?
            ORDER BY tag_key ASC, tag_value ASC, id ASC
            """,
            (session_id,),
        ).fetchall()
        return [
            TagDraft(
                session_id=int(r["session_id"]),
                tag_key=str(r["tag_key"]),
                tag_value=str(r["tag_value"]),
            )
            for r in rows
        ]
    finally:
        conn.close()
