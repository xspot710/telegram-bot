from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

import yaml
from dotenv import load_dotenv
from telegram.ext import Application

from .router import register_handlers
from .store.db import DBConfig, ensure_db


def _project_root() -> Path:
    # 從 main.py 往上找，直到找到 .env 為止
    current = Path(__file__).resolve()
    for parent in [current] + list(current.parents):
        if (parent / ".env").exists():
            return parent
    # fallback
    return Path(__file__).resolve().parents[3]


def load_settings(root: Path) -> dict:
    settings_path = root / "config" / "settings.yaml"
    return yaml.safe_load(settings_path.read_text(encoding="utf-8"))


def load_activities(root: Path) -> dict:
    activities_path = root / "config" / "activities.json"
    return json.loads(activities_path.read_text(encoding="utf-8"))


async def _run_bot(app: Application) -> None:
    """PTB async bootstrap to avoid event loop issues on newer Python versions."""
    await app.initialize()
    await app.start()
    await app.updater.start_polling(allowed_updates=["message", "callback_query"])

    print("✅ Bot is running... Press Ctrl+C to stop.")
    # keep running until interrupted
    try:
        await asyncio.Event().wait()
    finally:
        await app.updater.stop()
        await app.stop()
        await app.shutdown()


def main() -> None:
    root = _project_root()

    # Load .env from root
    load_dotenv(root / ".env")
    token = os.getenv("BOT_TOKEN")
    if not token:
        raise RuntimeError("BOT_TOKEN not found in .env")

    settings = load_settings(root)
    activities = load_activities(root)

    data_dir = root / settings["app"]["data_dir"]
    db_path = data_dir / settings["app"]["db_filename"]
    migration_sql_path = root / "src" / "bot" / "store" / "migrations" / "001_init.sql"

    # Ensure DB exists and tables created
    ensure_db(DBConfig(db_path=db_path, migration_sql_path=migration_sql_path))

    # Build bot
    app = Application.builder().token(token).build()

    # Put configs into bot_data (global shared)
    app.bot_data["settings"] = settings
    app.bot_data["activities"] = activities
    app.bot_data["db_path"] = db_path

    register_handlers(app)

    # IMPORTANT: create and run event loop explicitly
    asyncio.run(_run_bot(app))


if __name__ == "__main__":
    main()