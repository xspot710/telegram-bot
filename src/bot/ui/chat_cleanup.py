from __future__ import annotations

from telegram import Message
from telegram.error import BadRequest
from telegram.ext import ContextTypes


def set_ui_message(context: ContextTypes.DEFAULT_TYPE, key: str, chat_id: int, message_id: int) -> None:
    context.user_data[key] = {"chat_id": chat_id, "message_id": message_id}


def get_ui_message(context: ContextTypes.DEFAULT_TYPE, key: str) -> dict | None:
    value = context.user_data.get(key)
    return value if isinstance(value, dict) else None


async def safe_delete_message(context: ContextTypes.DEFAULT_TYPE, chat_id: int, message_id: int) -> None:
    try:
        await context.bot.delete_message(chat_id=chat_id, message_id=message_id)
    except BadRequest:
        return


async def safe_delete_message_obj(context: ContextTypes.DEFAULT_TYPE, message: Message | None) -> None:
    if not message:
        return
    await safe_delete_message(context, message.chat_id, message.message_id)


async def safe_delete_user_message(update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = getattr(update, "message", None)
    if message:
        await safe_delete_message_obj(context, message)


async def safe_edit_ui_message(
    context: ContextTypes.DEFAULT_TYPE,
    key: str,
    *,
    text: str,
    reply_markup=None,
) -> bool:
    ref = get_ui_message(context, key)
    if not ref:
        return False
    try:
        await context.bot.edit_message_text(
            chat_id=ref["chat_id"],
            message_id=ref["message_id"],
            text=text,
            reply_markup=reply_markup,
        )
        return True
    except BadRequest as exc:
        if "Message is not modified" in str(exc):
            return True
        return False
