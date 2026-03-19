from __future__ import annotations

import os
from pathlib import Path

import firebase_admin
from firebase_admin import credentials, firestore


def _resolve_credentials_path(root: Path) -> Path:
    raw = (
        os.getenv("FIREBASE_CREDENTIALS", "").strip()
        or os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "").strip()
    )
    if not raw:
        raise RuntimeError(
            "Firebase credentials path not found. Set FIREBASE_CREDENTIALS or "
            "GOOGLE_APPLICATION_CREDENTIALS in .env."
        )

    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = root / path
    return path.resolve()


def get_firebase_app(root: Path) -> firebase_admin.App:
    existing = firebase_admin._apps.get("[DEFAULT]")  # type: ignore[attr-defined]
    if existing is not None:
        return existing

    cred_path = _resolve_credentials_path(root)
    if not cred_path.exists():
        raise RuntimeError(f"Firebase credentials file not found: {cred_path}")

    cred = credentials.Certificate(str(cred_path))
    return firebase_admin.initialize_app(cred)


def get_firestore_client(root: Path) -> firestore.Client:
    app = get_firebase_app(root)
    return firestore.client(app=app)
