from __future__ import annotations

from telegram import Update
from telegram.ext import ContextTypes


async def on_unknown(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message:
        await update.message.reply_text("我目前只支援 /start 或 /menu 來打開選單。")