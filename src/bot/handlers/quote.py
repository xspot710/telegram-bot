from __future__ import annotations

from telegram import Update
from telegram.ext import ContextTypes

from ..ui.keyboards import CB_QUOTE


async def on_quote_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q:
        return
    await q.answer()

    data = q.data or ""
    if data != f"{CB_QUOTE}:ack":
        return

    # delete the quote message
    try:
        if q.message:
            await q.message.delete()
    except Exception:
        # fallback: if delete fails, at least acknowledge visually
        try:
            await q.edit_message_text("👍")
        except Exception:
            pass