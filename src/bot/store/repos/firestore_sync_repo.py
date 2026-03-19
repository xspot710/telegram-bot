from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..db import get_conn


@dataclass(frozen=True)
class FirestoreSyncStateRow:
    entity_type: str
    entity_id: str
    payload_hash: str
    user_key: str
    synced_at_ts: int


def list_sync_state_for_user(db_path: Path, user_key: str) -> list[FirestoreSyncStateRow]:
    conn = get_conn(db_path)
    try:
        rows = conn.execute(
            """
            SELECT entity_type, entity_id, payload_hash, user_key, synced_at_ts
            FROM firestore_sync_state
            WHERE user_key = ?
            ORDER BY entity_type ASC, entity_id ASC
            """,
            (user_key,),
        ).fetchall()
        return [
            FirestoreSyncStateRow(
                entity_type=str(r["entity_type"]),
                entity_id=str(r["entity_id"]),
                payload_hash=str(r["payload_hash"]),
                user_key=str(r["user_key"]),
                synced_at_ts=int(r["synced_at_ts"]),
            )
            for r in rows
        ]
    finally:
        conn.close()


def list_all_sync_state(db_path: Path) -> list[FirestoreSyncStateRow]:
    conn = get_conn(db_path)
    try:
        rows = conn.execute(
            """
            SELECT entity_type, entity_id, payload_hash, user_key, synced_at_ts
            FROM firestore_sync_state
            ORDER BY user_key ASC, entity_type ASC, entity_id ASC
            """
        ).fetchall()
        return [
            FirestoreSyncStateRow(
                entity_type=str(r["entity_type"]),
                entity_id=str(r["entity_id"]),
                payload_hash=str(r["payload_hash"]),
                user_key=str(r["user_key"]),
                synced_at_ts=int(r["synced_at_ts"]),
            )
            for r in rows
        ]
    finally:
        conn.close()


def upsert_sync_state(
    db_path: Path,
    entity_type: str,
    entity_id: str,
    payload_hash: str,
    user_key: str,
    synced_at_ts: int,
) -> None:
    conn = get_conn(db_path)
    try:
        conn.execute(
            """
            INSERT INTO firestore_sync_state (entity_type, entity_id, payload_hash, user_key, synced_at_ts)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(entity_type, entity_id)
            DO UPDATE SET
              payload_hash = excluded.payload_hash,
              user_key = excluded.user_key,
              synced_at_ts = excluded.synced_at_ts
            """,
            (entity_type, entity_id, payload_hash, user_key, synced_at_ts),
        )
        conn.commit()
    finally:
        conn.close()


def delete_sync_state(db_path: Path, entity_type: str, entity_id: str) -> None:
    conn = get_conn(db_path)
    try:
        conn.execute(
            "DELETE FROM firestore_sync_state WHERE entity_type = ? AND entity_id = ?",
            (entity_type, entity_id),
        )
        conn.commit()
    finally:
        conn.close()
