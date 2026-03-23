from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..db import get_conn


@dataclass(frozen=True)
class SyncTombstoneRow:
    entity_type: str
    sync_id: str
    user_key: str
    deleted_at_ts: int


def list_all_tombstones(db_path: Path) -> list[SyncTombstoneRow]:
    conn = get_conn(db_path)
    try:
        rows = conn.execute(
            """
            SELECT entity_type, sync_id, user_key, deleted_at_ts
            FROM sync_tombstones
            ORDER BY user_key ASC, entity_type ASC, sync_id ASC
            """
        ).fetchall()
        return [
            SyncTombstoneRow(
                entity_type=str(r["entity_type"]),
                sync_id=str(r["sync_id"]),
                user_key=str(r["user_key"]),
                deleted_at_ts=int(r["deleted_at_ts"]),
            )
            for r in rows
        ]
    finally:
        conn.close()


def upsert_tombstone(
    db_path: Path,
    entity_type: str,
    sync_id: str,
    user_key: str,
    deleted_at_ts: int,
) -> None:
    conn = get_conn(db_path)
    try:
        conn.execute(
            """
            INSERT INTO sync_tombstones (entity_type, sync_id, user_key, deleted_at_ts)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(entity_type, sync_id)
            DO UPDATE SET
              user_key = excluded.user_key,
              deleted_at_ts = excluded.deleted_at_ts
            """,
            (entity_type, sync_id, user_key, deleted_at_ts),
        )
        conn.commit()
    finally:
        conn.close()


def delete_tombstone(db_path: Path, entity_type: str, sync_id: str) -> None:
    conn = get_conn(db_path)
    try:
        conn.execute(
            "DELETE FROM sync_tombstones WHERE entity_type = ? AND sync_id = ?",
            (entity_type, sync_id),
        )
        conn.commit()
    finally:
        conn.close()
