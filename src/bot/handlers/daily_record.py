from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from telegram import Update
from telegram.ext import ContextTypes

from ..store.repos.user_repo import ensure_user
from ..store.repos.record_repo import DailyRecordDraft, upsert_daily_record, local_today_str
from ..ui.keyboards import CB_DAILY, build_daily_retinol_kb


UD_DAILY_RETINOL_CHOICE = "daily_retinol_choice"


async def start_retinol(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query:
        return
    await query.answer()

    context.user_data[UD_DAILY_RETINOL_CHOICE] = None
    await query.edit_message_text(
        "🧴 A醇（日常記錄）\n\n今天有使用嗎？",
        reply_markup=build_daily_retinol_kb(None),
    )


async def on_daily_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query:
        return
    await query.answer()

    data = query.data or ""
    if not data.startswith(f"{CB_DAILY}:retinol:"):
        return

    settings = context.bot_data["settings"]
    tz = settings["app"]["timezone"]
    db_path = context.bot_data["db_path"]

    user_id = query.from_user.id
    action = data.split(":")[-1]

    if action in ("yes", "no"):
        context.user_data[UD_DAILY_RETINOL_CHOICE] = action
        await query.edit_message_text(
            "🧴 A醇（日常記錄）\n\n今天有使用嗎？",
            reply_markup=build_daily_retinol_kb(action),
        )
        return

    if action == "discard":
        context.user_data.pop(UD_DAILY_RETINOL_CHOICE, None)
        await query.edit_message_text("🗑 已丟棄（未存檔）。\n\n你可以用 /menu 繼續。")
        return

    if action == "confirm":
        choice: Optional[str] = context.user_data.get(UD_DAILY_RETINOL_CHOICE)
        if choice not in ("yes", "no"):
            await query.edit_message_text(
                "請先選擇『有用 / 沒用』再確認。",
                reply_markup=build_daily_retinol_kb(choice),
            )
            return

        ensure_user(db_path, user_id, tz)
        day_str = local_today_str(tz)

        upsert_daily_record(
            db_path,
            DailyRecordDraft(
                telegram_user_id=user_id,
                record_key="retinol",
                record_value="1" if choice == "yes" else "0",
                record_date=day_str,
            ),
        )

        context.user_data.pop(UD_DAILY_RETINOL_CHOICE, None)
        await query.edit_message_text(f"✅ 已存檔：A醇（{day_str}）= {'有用' if choice=='yes' else '沒用'}\n\n你可以用 /menu 繼續。")
        return