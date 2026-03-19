# Life Tracker Telegram Bot (SQLite)

## Setup
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Firebase / Firestore credentials

Put your Firebase service account JSON at `data/firebase/serviceAccountKey.json`
and set `FIREBASE_CREDENTIALS` in `.env`.

The `data/` folder is already ignored by Git, so the JSON key will not be
committed unless you force-add it manually.
