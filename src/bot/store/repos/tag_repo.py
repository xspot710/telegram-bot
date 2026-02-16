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