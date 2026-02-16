from __future__ import annotations

from telegram import Update
from telegram.ext import ContextTypes


async def on_unknown(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message:
        await update.message.reply_text("我目前建議你用 /menu 打開選單開始記錄。")