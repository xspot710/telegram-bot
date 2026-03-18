from __future__ import annotations

from telegram import Update
from telegram.ext import ContextTypes

from ..ui.chat_cleanup import safe_delete_user_message

async def on_unknown(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message:
        await safe_delete_user_message(update, context)
        await update.message.reply_text("我目前建議你用 /menu 打開選單開始記錄。")
