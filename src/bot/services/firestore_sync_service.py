from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import firebase_admin
from firebase_admin import credentials, firestore

from ..store.repos.record_repo import (
    delete_daily_record_by_sync_id,
    list_all_daily_record_entries,
    upsert_daily_record_from_sync,
)
from ..store.repos.segment_repo import SegmentDraft, list_segments_for_session, replace_segments
from ..store.repos.session_attribute_repo import SessionAttributeDraft, list_session_attributes, replace_session_attributes
from ..store.repos.session_repo import (
    delete_session_by_sync_id,
    list_all_session_details,
    set_session_parent_by_sync_id,
    upsert_session_from_sync,
)
from ..store.repos.sync_tombstone_repo import delete_tombstone, list_all_tombstones, upsert_tombstone
from ..store.repos.tag_repo import TagDraft, list_tags_for_session, replace_tags
from ..store.repos.user_repo import ensure_user


_APP_NAME = "telegram-bot-sync"


@dataclass(frozen=True)
class SyncState:
    entity_type: str
    sync_id: str
    user_key: str
    kind: str  # active | deleted
    updated_at_ts: int
    payload: dict[str, Any] | None
    payload_hash: str | None
    doc_ref: Any | None = None


@dataclass(frozen=True)
class FirestoreSyncResult:
    pushed_active: int
    pulled_active: int
    pushed_deleted: int
    pulled_deleted: int
    skipped: int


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
    return os.getenv("FIRESTORE_PROJECT_ID", "").strip()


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


def _doc_ref(client, user_key: str, entity_type: str, sync_id: str):
    return (
        client.collection("users")
        .document(user_key)
        .collection("mirror")
        .document(f"{entity_type}:{sync_id}")
    )


def _session_payload(detail, parent_sync_id: str | None, segments, attrs, tags) -> dict[str, Any]:
    return {
        "sync_id": detail.sync_id,
        "session_id": detail.session_id,
        "session_code": detail.session_code,
        "telegram_user_id": detail.telegram_user_id,
        "activity_type_id": detail.activity_type_id,
        "status": detail.status,
        "start_ts": detail.start_ts,
        "end_ts": detail.end_ts,
        "note": detail.note,
        "parent_sync_id": parent_sync_id,
        "created_at_ts": detail.created_at_ts,
        "updated_at_ts": detail.updated_at_ts,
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
        "sync_id": entry.sync_id,
        "record_id": entry.record_id,
        "telegram_user_id": entry.telegram_user_id,
        "record_key": entry.record_key,
        "record_value": entry.record_value,
        "record_ts": entry.record_ts,
        "created_at_ts": entry.created_at_ts,
        "updated_at_ts": entry.updated_at_ts,
    }


def _build_local_states(db_path: Path) -> dict[tuple[str, str], SyncState]:
    states: dict[tuple[str, str], SyncState] = {}

    sessions = list_all_session_details(db_path)
    session_sync_by_id = {detail.session_id: detail.sync_id for detail in sessions}
    for detail in sessions:
        parent_sync_id = session_sync_by_id.get(detail.parent_session_id) if detail.parent_session_id is not None else None
        payload = _session_payload(
            detail,
            parent_sync_id,
            list_segments_for_session(db_path, detail.session_id),
            list_session_attributes(db_path, detail.session_id),
            list_tags_for_session(db_path, detail.session_id),
        )
        key = ("session", detail.sync_id)
        states[key] = SyncState(
            entity_type="session",
            sync_id=detail.sync_id,
            user_key=str(detail.telegram_user_id),
            kind="active",
            updated_at_ts=detail.updated_at_ts,
            payload=payload,
            payload_hash=_hash_payload(payload),
        )

    for entry in list_all_daily_record_entries(db_path):
        payload = _daily_record_payload(entry)
        key = ("daily_record_event", entry.sync_id)
        states[key] = SyncState(
            entity_type="daily_record_event",
            sync_id=entry.sync_id,
            user_key=str(entry.telegram_user_id),
            kind="active",
            updated_at_ts=entry.updated_at_ts,
            payload=payload,
            payload_hash=_hash_payload(payload),
        )

    for row in list_all_tombstones(db_path):
        key = (row.entity_type, row.sync_id)
        existing = states.get(key)
        if existing and existing.updated_at_ts >= row.deleted_at_ts:
            continue
        states[key] = SyncState(
            entity_type=row.entity_type,
            sync_id=row.sync_id,
            user_key=row.user_key,
            kind="deleted",
            updated_at_ts=row.deleted_at_ts,
            payload=None,
            payload_hash=None,
        )

    return states


def _legacy_sync_id(entity_type: str, payload: dict[str, Any], meta: dict[str, Any], doc_id: str) -> str:
    sync_id = str(payload.get("sync_id") or meta.get("sync_id") or "").strip()
    if sync_id:
        return sync_id
    if entity_type == "session" and payload.get("session_id") is not None:
        return f"session-{payload['session_id']}"
    if entity_type == "daily_record_event" and payload.get("record_id") is not None:
        return f"daily-record-event-{payload['record_id']}"
    if ":" in doc_id:
        return doc_id.split(":", 1)[1]
    return doc_id


def _build_remote_states(client) -> dict[tuple[str, str], SyncState]:
    states: dict[tuple[str, str], SyncState] = {}
    for snap in client.collection_group("mirror").stream():
        data = snap.to_dict() or {}
        meta = dict(data.get("_meta") or {})
        entity_type = str(meta.get("entity_type") or snap.id.split(":", 1)[0])
        sync_id = _legacy_sync_id(entity_type, data, meta, snap.id)
        user_key = str(meta.get("user_key") or snap.reference.parent.parent.id)
        kind = "deleted" if bool(meta.get("is_deleted")) else "active"
        updated_at_ts = int(meta.get("updated_at_ts") or data.get("updated_at_ts") or data.get("created_at_ts") or 0)
        payload = None if kind == "deleted" else {k: v for k, v in data.items() if k != "_meta"}
        payload_hash = None
        if payload is not None:
            payload_hash = str(meta.get("payload_hash") or _hash_payload(payload))

        key = (entity_type, sync_id)
        states[key] = SyncState(
            entity_type=entity_type,
            sync_id=sync_id,
            user_key=user_key,
            kind=kind,
            updated_at_ts=updated_at_ts,
            payload=payload,
            payload_hash=payload_hash,
            doc_ref=snap.reference,
        )
    return states


def _remote_doc_payload(state: SyncState) -> dict[str, Any]:
    if state.kind == "deleted":
        return {
            "sync_id": state.sync_id,
            "_meta": {
                "entity_type": state.entity_type,
                "sync_id": state.sync_id,
                "user_key": state.user_key,
                "updated_at_ts": state.updated_at_ts,
                "is_deleted": True,
                "source": "sqlite",
            },
        }

    return {
        **(state.payload or {}),
        "_meta": {
            "entity_type": state.entity_type,
            "sync_id": state.sync_id,
            "user_key": state.user_key,
            "payload_hash": state.payload_hash,
            "updated_at_ts": state.updated_at_ts,
            "is_deleted": False,
            "source": "sqlite",
        },
    }


def _pick_winner(local: SyncState, remote: SyncState) -> str:
    if local.updated_at_ts > remote.updated_at_ts:
        return "local"
    if remote.updated_at_ts > local.updated_at_ts:
        return "remote"

    if local.kind != remote.kind:
        return "local" if local.kind == "deleted" else "remote"
    if local.kind == "active" and local.payload_hash != remote.payload_hash:
        return "local"
    return "same"


def _apply_remote_deleted(db_path: Path, state: SyncState) -> None:
    deleted = False
    if state.entity_type == "session":
        deleted = delete_session_by_sync_id(
            db_path,
            sync_id=state.sync_id,
            record_deleted_at_ts=state.updated_at_ts,
        )
    elif state.entity_type == "daily_record_event":
        deleted = delete_daily_record_by_sync_id(
            db_path,
            sync_id=state.sync_id,
            record_deleted_at_ts=state.updated_at_ts,
        )

    if not deleted:
        upsert_tombstone(
            db_path,
            entity_type=state.entity_type,
            sync_id=state.sync_id,
            user_key=state.user_key,
            deleted_at_ts=state.updated_at_ts,
        )


def _apply_remote_active_sessions(db_path: Path, states: list[SyncState], default_timezone: str) -> None:
    parent_links: list[tuple[str, str | None]] = []

    for state in states:
        payload = state.payload or {}
        telegram_user_id = int(payload["telegram_user_id"])
        ensure_user(db_path, telegram_user_id, default_timezone)
        session_id = upsert_session_from_sync(
            db_path,
            sync_id=state.sync_id,
            session_code=str(payload["session_code"]) if payload.get("session_code") else None,
            telegram_user_id=telegram_user_id,
            activity_type_id=str(payload["activity_type_id"]),
            status=str(payload["status"]),
            start_ts=int(payload["start_ts"]),
            end_ts=int(payload["end_ts"]) if payload.get("end_ts") is not None else None,
            note=str(payload["note"]) if payload.get("note") is not None else None,
            created_at_ts=int(payload["created_at_ts"]),
            updated_at_ts=int(payload["updated_at_ts"]),
        )

        replace_segments(
            db_path,
            session_id,
            [
                SegmentDraft(
                    session_id=session_id,
                    segment_type=str(seg["segment_type"]),
                    start_ts=int(seg["start_ts"]),
                    end_ts=int(seg["end_ts"]) if seg.get("end_ts") is not None else None,
                    note=str(seg["note"]) if seg.get("note") is not None else None,
                )
                for seg in list(payload.get("segments") or [])
            ],
        )
        replace_session_attributes(
            db_path,
            session_id,
            [
                SessionAttributeDraft(
                    session_id=session_id,
                    attr_key=str(attr["attr_key"]),
                    attr_value=str(attr["attr_value"]),
                )
                for attr in list(payload.get("attributes") or [])
            ],
        )
        replace_tags(
            db_path,
            session_id,
            [
                TagDraft(
                    session_id=session_id,
                    tag_key=str(tag["tag_key"]),
                    tag_value=str(tag["tag_value"]),
                )
                for tag in list(payload.get("tags") or [])
            ],
        )
        parent_links.append((state.sync_id, str(payload["parent_sync_id"]) if payload.get("parent_sync_id") is not None else None))
        delete_tombstone(db_path, "session", state.sync_id)

    for sync_id, parent_sync_id in parent_links:
        set_session_parent_by_sync_id(db_path, sync_id=sync_id, parent_sync_id=parent_sync_id)


def _apply_remote_active_records(db_path: Path, states: list[SyncState], default_timezone: str) -> None:
    for state in states:
        payload = state.payload or {}
        telegram_user_id = int(payload["telegram_user_id"])
        ensure_user(db_path, telegram_user_id, default_timezone)
        upsert_daily_record_from_sync(
            db_path,
            sync_id=state.sync_id,
            telegram_user_id=telegram_user_id,
            record_key=str(payload["record_key"]),
            record_value=str(payload["record_value"]),
            record_ts=int(payload["record_ts"]),
            created_at_ts=int(payload["created_at_ts"]),
            updated_at_ts=int(payload["updated_at_ts"]),
        )
        delete_tombstone(db_path, "daily_record_event", state.sync_id)


def sync_sqlite_to_firestore(
    db_path: Path,
    root: Path | None = None,
    *,
    default_timezone: str = "Australia/Melbourne",
) -> FirestoreSyncResult:
    client = _get_firestore_client(root)
    local_states = _build_local_states(db_path)
    remote_states = _build_remote_states(client)

    to_push: list[SyncState] = []
    to_pull_active: list[SyncState] = []
    to_pull_deleted: list[SyncState] = []
    skipped = 0

    all_keys = set(local_states) | set(remote_states)
    for key in all_keys:
        local = local_states.get(key)
        remote = remote_states.get(key)

        if local is None and remote is not None:
            if remote.kind == "deleted":
                to_pull_deleted.append(remote)
            else:
                to_pull_active.append(remote)
            continue

        if remote is None and local is not None:
            to_push.append(local)
            continue

        assert local is not None and remote is not None
        winner = _pick_winner(local, remote)
        if winner == "local":
            to_push.append(local)
        elif winner == "remote":
            if remote.kind == "deleted":
                to_pull_deleted.append(remote)
            else:
                to_pull_active.append(remote)
        else:
            skipped += 1

    pushed_active = 0
    pushed_deleted = 0
    for state in to_push:
        ref = state.doc_ref or _doc_ref(client, state.user_key, state.entity_type, state.sync_id)
        ref.set(_remote_doc_payload(state))
        if state.kind == "deleted":
            pushed_deleted += 1
        else:
            pushed_active += 1

    for state in to_pull_deleted:
        _apply_remote_deleted(db_path, state)

    session_states = [state for state in to_pull_active if state.entity_type == "session"]
    record_states = [state for state in to_pull_active if state.entity_type == "daily_record_event"]
    _apply_remote_active_sessions(db_path, session_states, default_timezone)
    _apply_remote_active_records(db_path, record_states, default_timezone)

    return FirestoreSyncResult(
        pushed_active=pushed_active,
        pulled_active=len(to_pull_active),
        pushed_deleted=pushed_deleted,
        pulled_deleted=len(to_pull_deleted),
        skipped=skipped,
    )
