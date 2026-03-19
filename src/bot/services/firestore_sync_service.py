from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import firebase_admin
from firebase_admin import credentials, firestore

from ..store.repos.firestore_sync_repo import delete_sync_state, list_all_sync_state, upsert_sync_state
from ..store.repos.record_repo import list_all_daily_record_entries
from ..store.repos.segment_repo import list_segments_for_session
from ..store.repos.session_attribute_repo import list_session_attributes
from ..store.repos.session_repo import list_all_session_details
from ..store.repos.tag_repo import list_tags_for_session


_APP_NAME = "telegram-bot-sync"


@dataclass(frozen=True)
class SyncEntity:
    entity_type: str
    entity_id: str
    user_key: str
    payload: dict[str, Any]
    payload_hash: str


@dataclass(frozen=True)
class FirestoreSyncResult:
    inserted: int
    updated: int
    deleted: int
    skipped: int


def _now_ts() -> int:
    return int(datetime.now(timezone.utc).timestamp())


def _normalize(data: Any) -> Any:
    if isinstance(data, dict):
        return {k: _normalize(v) for k, v in sorted(data.items())}
    if isinstance(data, list):
        return [_normalize(v) for v in data]
    return data


def _hash_payload(payload: dict[str, Any]) -> str:
    normalized = _normalize(payload)
    raw = json.dumps(normalized, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _service_account_path(root: Path | None = None) -> Path:
    raw = (
        os.getenv("FIREBASE_SERVICE_ACCOUNT_PATH", "").strip()
        or os.getenv("FIREBASE_CREDENTIALS", "").strip()
    )
    if not raw:
        raise RuntimeError("FIREBASE_SERVICE_ACCOUNT_PATH / FIREBASE_CREDENTIALS not found in environment")

    path = Path(raw).expanduser()
    if path.is_absolute():
        return path.resolve()
    if root is not None:
        return (root / path).resolve()
    return path.resolve()


def _project_id() -> str:
    raw = os.getenv("FIRESTORE_PROJECT_ID", "").strip()
    if raw:
        return raw
    return ""


def _get_firestore_client(root: Path | None = None):
    try:
        app = firebase_admin.get_app(_APP_NAME)
    except ValueError:
        cred = credentials.Certificate(str(_service_account_path(root)))
        kwargs = {"credential": cred, "name": _APP_NAME}
        project_id = _project_id()
        if project_id:
            kwargs["options"] = {"projectId": project_id}
        app = firebase_admin.initialize_app(**kwargs)
    return firestore.client(app=app)


def _session_payload(detail, segments, attrs, tags) -> dict[str, Any]:
    return {
        "session_id": detail.session_id,
        "telegram_user_id": detail.telegram_user_id,
        "activity_type_id": detail.activity_type_id,
        "status": detail.status,
        "start_ts": detail.start_ts,
        "end_ts": detail.end_ts,
        "note": detail.note,
        "parent_session_id": detail.parent_session_id,
        "segments": [
            {
                "segment_type": seg.segment_type,
                "start_ts": seg.start_ts,
                "end_ts": seg.end_ts,
                "note": seg.note,
            }
            for seg in segments
        ],
        "attributes": [
            {"attr_key": attr.attr_key, "attr_value": attr.attr_value}
            for attr in attrs
        ],
        "tags": [
            {"tag_key": tag.tag_key, "tag_value": tag.tag_value}
            for tag in tags
        ],
    }


def _daily_record_payload(entry) -> dict[str, Any]:
    return {
        "record_id": entry.record_id,
        "telegram_user_id": entry.telegram_user_id,
        "record_key": entry.record_key,
        "record_value": entry.record_value,
        "record_ts": entry.record_ts,
    }


def _build_entities(db_path: Path) -> list[SyncEntity]:
    entities: list[SyncEntity] = []

    for detail in list_all_session_details(db_path):
        payload = _session_payload(
            detail,
            list_segments_for_session(db_path, detail.session_id),
            list_session_attributes(db_path, detail.session_id),
            list_tags_for_session(db_path, detail.session_id),
        )
        user_key = str(detail.telegram_user_id)
        entities.append(
            SyncEntity(
                entity_type="session",
                entity_id=str(detail.session_id),
                user_key=user_key,
                payload=payload,
                payload_hash=_hash_payload(payload),
            )
        )

    for entry in list_all_daily_record_entries(db_path):
        payload = _daily_record_payload(entry)
        user_key = str(entry.telegram_user_id)
        entities.append(
            SyncEntity(
                entity_type="daily_record_event",
                entity_id=str(entry.record_id),
                user_key=user_key,
                payload=payload,
                payload_hash=_hash_payload(payload),
            )
        )

    return entities


def _doc_ref(client, entity: SyncEntity):
    return (
        client.collection("users")
        .document(entity.user_key)
        .collection("mirror")
        .document(f"{entity.entity_type}:{entity.entity_id}")
    )


def sync_sqlite_to_firestore(db_path: Path, root: Path | None = None) -> FirestoreSyncResult:
    client = _get_firestore_client(root)
    entities = _build_entities(db_path)

    current = {(e.entity_type, e.entity_id): e for e in entities}
    existing_rows = list_all_sync_state(db_path)
    existing = {(r.entity_type, r.entity_id): r for r in existing_rows}

    to_upsert: list[SyncEntity] = []
    inserted = 0
    updated = 0
    skipped = 0

    for key, entity in current.items():
        prev = existing.get(key)
        if not prev:
            to_upsert.append(entity)
            inserted += 1
        elif prev.payload_hash != entity.payload_hash:
            to_upsert.append(entity)
            updated += 1
        else:
            skipped += 1

    to_delete = [row for key, row in existing.items() if key not in current]

    # Firestore batch limit is 500 operations.
    operations: list[tuple[str, Any, Any]] = []
    for entity in to_upsert:
        payload = {
            **entity.payload,
            "_meta": {
                "entity_type": entity.entity_type,
                "entity_id": entity.entity_id,
                "payload_hash": entity.payload_hash,
                "synced_at_ts": _now_ts(),
                "source": "sqlite",
            },
        }
        operations.append(("set", _doc_ref(client, entity), payload))

    for row in to_delete:
        user_key = row.user_key
        doc_ref = client.collection("users").document(user_key).collection("mirror").document(
            f"{row.entity_type}:{row.entity_id}"
        )
        operations.append(("delete", doc_ref, None))

    for i in range(0, len(operations), 500):
        batch = client.batch()
        for op, ref, payload in operations[i:i + 500]:
            if op == "set":
                batch.set(ref, payload)
            else:
                batch.delete(ref)
        if operations[i:i + 500]:
            batch.commit()

    synced_at_ts = _now_ts()
    for entity in to_upsert:
        upsert_sync_state(
            db_path,
            entity_type=entity.entity_type,
            entity_id=entity.entity_id,
            payload_hash=entity.payload_hash,
            user_key=entity.user_key,
            synced_at_ts=synced_at_ts,
        )

    for row in to_delete:
        delete_sync_state(db_path, row.entity_type, row.entity_id)

    return FirestoreSyncResult(
        inserted=inserted,
        updated=updated,
        deleted=len(to_delete),
        skipped=skipped,
    )
