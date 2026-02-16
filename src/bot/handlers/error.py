from __future__ import annotations

import traceback
from telegram import Update
from telegram.ext import ContextTypes


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    print("❌ Unhandled exception:")
    traceback.print_exception(context.error)

    # optional: notify user
    if isinstance(update, Update) and update.effective_message:
        await update.effective_message.reply_text("發生錯誤，我已把錯誤記錄下來。請再試一次或用 /menu 重新開始。")