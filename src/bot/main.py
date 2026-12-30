from __future__ import annotations

import asyncio
import json
import os
import sys
import traceback
from pathlib import Path

import yaml
from dotenv import load_dotenv
from telegram.ext import Application

from .router import register_handlers
from .store.db import DBConfig, ensure_db


def _project_root() -> Path:
    # src/bot/main.py belongs to this checkout, even when .env is absent.
    return Path(__file__).resolve().parents[2]


def _parse_owner_id(raw: str | None) -> int | None:
    value = (raw or "").strip()
    if not (value.isascii() and value.isdecimal() and len(value) <= 19):
        return None
    return int(value) or None


def load_settings(root: Path) -> dict:
    settings_path = root / "config" / "settings.yaml"
    return yaml.safe_load(settings_path.read_text(encoding="utf-8"))


def load_activities(root: Path) -> dict:
    activities_path = root / "config" / "activities.json"
    return json.loads(activities_path.read_text(encoding="utf-8"))


async def _run_bot(app: Application) -> None:
    await app.initialize()
    await app.start()
    await app.updater.start_polling(allowed_updates=["message", "callback_query"])

    print("✅ Bot is running... Press Ctrl+C to stop.", flush=True)

    try:
        await asyncio.Event().wait()  # keep alive
    finally:
        try:
            await app.updater.stop()
        except RuntimeError:
            pass
        try:
            await app.stop()
        except RuntimeError:
            pass
        try:
            await app.shutdown()
        except RuntimeError:
            pass


async def _main_async() -> None:
    print("🔧 Booting bot...", flush=True)

    root = _project_root()
    print(f"📁 Project root = {root}", flush=True)

    env_path = root / ".env"
    print(f"🔐 Loading .env from: {env_path}", flush=True)
    load_dotenv(env_path)

    token = os.getenv("BOT_TOKEN")
    if not token:
        raise RuntimeError("Set BOT_TOKEN in the environment or the project .env file")

    settings = load_settings(root)
    activities = load_activities(root)

    data_dir = root / settings["app"]["data_dir"]
    db_path = data_dir / settings["app"]["db_filename"]
    migration_sql_path = root / "src" / "bot" / "store" / "migrations" / "001_init.sql"

    print(f"🗄️ DB path = {db_path}", flush=True)
    print(f"🧱 Migration SQL = {migration_sql_path}", flush=True)

    ensure_db(DBConfig(db_path=db_path, migration_sql_path=migration_sql_path))

    app = Application.builder().token(token).build()
    app.bot_data["root"] = root
    app.bot_data["settings"] = settings
    app.bot_data["activities"] = activities
    app.bot_data["db_path"] = db_path
    app.bot_data["owner_user_id"] = _parse_owner_id(os.getenv("OWNER_USER_ID"))

    register_handlers(app)

    print("✅ Starting polling... (Ctrl+C to stop)", flush=True)
    await _run_bot(app)


def main() -> None:
    try:
        asyncio.run(_main_async())
    except KeyboardInterrupt:
        print("\n👋 Stopped by user.", flush=True)
    except Exception:
        print("❌ Bot crashed during startup:", flush=True)
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
