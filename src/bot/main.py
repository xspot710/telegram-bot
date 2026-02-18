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
    current = Path(__file__).resolve()
    for parent in [current] + list(current.parents):
        if (parent / ".env").exists():
            return parent
    return Path(__file__).resolve().parents[3]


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
        await app.updater.stop()
        await app.stop()
        await app.shutdown()


def main() -> None:
    try:
        print("🔧 Booting bot...", flush=True)

        root = _project_root()
        print(f"📁 Project root = {root}", flush=True)

        env_path = root / ".env"
        print(f"🔐 Loading .env from: {env_path}", flush=True)
        load_dotenv(env_path)

        token = os.getenv("BOT_TOKEN")
        if not token:
            raise RuntimeError("BOT_TOKEN not found in .env")

        settings = load_settings(root)
        activities = load_activities(root)

        data_dir = root / settings["app"]["data_dir"]
        db_path = data_dir / settings["app"]["db_filename"]
        migration_sql_path = root / "src" / "bot" / "store" / "migrations" / "001_init.sql"

        print(f"🗄️ DB path = {db_path}", flush=True)
        print(f"🧱 Migration SQL = {migration_sql_path}", flush=True)

        ensure_db(DBConfig(db_path=db_path, migration_sql_path=migration_sql_path))

        app = Application.builder().token(token).build()

        # shared configs
        app.bot_data["root"] = root
        app.bot_data["settings"] = settings
        app.bot_data["activities"] = activities
        app.bot_data["db_path"] = db_path

        register_handlers(app)

        # ✅ Python 3.12+ / 3.14: 반드시 event loop를 명확히 만들어야 함
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

        print("✅ Starting polling... (Ctrl+C to stop)", flush=True)
        loop.run_until_complete(_run_bot(app))

    except KeyboardInterrupt:
        print("\n👋 Stopped by user.", flush=True)
    except Exception:
        print("❌ Bot crashed during startup:", flush=True)
        traceback.print_exc()
        sys.exit(1)
    finally:
        try:
            loop = asyncio.get_event_loop()
            if loop and not loop.is_closed():
                loop.close()
        except Exception:
            pass


if __name__ == "__main__":
    main()
