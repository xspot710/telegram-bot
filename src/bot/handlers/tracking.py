from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from telegram import Update
from telegram.ext import (
    ContextTypes,
    ConversationHandler,
    CallbackQueryHandler,
    MessageHandler,
    filters,
)

from ..services.time_service import utc_ts_now, utc_ts_to_local_str, parse_user_datetime_to_utc_ts
from ..ui.keyboards import CB_TRK, build_tracking_active_kb, build_tracking_review_kb
from ..store.repos.user_repo import ensure_user
from ..store.repos.session_repo import SessionDraft, insert_session


# Conversation states
EDIT_START, EDIT_END, EDIT_NOTE = range(3)

UD_DRAFT = "draft_session"
UD_EDIT_TARGET = "edit_target"
UD_EDIT_ACTIVITY_MODE = "edit_activity_mode"
UD_MENU_PARENT_ID = "menu_parent_id"  # reuse existing


@dataclass
class DraftSession:
    telegram_user_id: int
    activity_type_id: str
    activity_label: str
    start_ts: int
    end_ts: Optional[int] = None
    note: Optional[str] = None


def _time_cfg(context: ContextTypes.DEFAULT_TYPE) -> tuple[str, str]:
    settings = context.bot_data["settings"]
    tz = settings["app"]["timezone"]
    fmt = settings["ui"]["time_format"]
    return tz, fmt


def _render_active_text(d: DraftSession, tz: str, fmt: str) -> str:
    start_local = utc_ts_to_local_str(d.start_ts, tz, fmt)
    return (
        f"🟢 活動進行中\n"
        f"活動：{d.activity_label}\n"
        f"開始：{start_local}\n\n"
        f"你可以隨時結束或編輯開始時間。"
    )


def _render_review_text(d: DraftSession, tz: str, fmt: str) -> str:
    start_local = utc_ts_to_local_str(d.start_ts, tz, fmt)
    end_local = utc_ts_to_local_str(d.end_ts or d.start_ts, tz, fmt) if d.end_ts else "（未設定）"
    note = d.note or "（無）"
    return (
        f"🧾 活動確認\n"
        f"活動：{d.activity_label}\n"
        f"開始：{start_local}\n"
        f"結束：{end_local}\n"
        f"備註：{note}\n\n"
        f"請確認內容，按 ✅確認存檔 才會寫入資料庫。"
    )


async def start_activity_from_leaf(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    activity_type_id: str,
    activity_label: str,
) -> None:
    query = update.callback_query
    if not query:
        return
    await query.answer()

    telegram_user_id = query.from_user.id
    d = DraftSession(
        telegram_user_id=telegram_user_id,
        activity_type_id=activity_type_id,
        activity_label=activity_label,
        start_ts=utc_ts_now(),
    )
    context.user_data[UD_DRAFT] = d
    context.user_data.pop(UD_EDIT_ACTIVITY_MODE, None)

    tz, fmt = _time_cfg(context)
    await query.edit_message_text(text=_render_active_text(d, tz, fmt), reply_markup=build_tracking_active_kb())


def build_conversation_handler() -> ConversationHandler:
    """
    Only handles tracking callbacks (trk:*) and text inputs for edit start/end/note.
    Menu callbacks are handled by menu.py to avoid handler conflicts.
    """
    return ConversationHandler(
        entry_points=[CallbackQueryHandler(on_tracking_callback, pattern=f"^{CB_TRK}:")],
        states={
            EDIT_START: [MessageHandler(filters.TEXT & ~filters.COMMAND, on_edit_start_input)],
            EDIT_END: [MessageHandler(filters.TEXT & ~filters.COMMAND, on_edit_end_input)],
            EDIT_NOTE: [MessageHandler(filters.TEXT & ~filters.COMMAND, on_edit_note_input)],
        },
        fallbacks=[CallbackQueryHandler(on_tracking_callback, pattern=f"^{CB_TRK}:")],
        allow_reentry=True,
    )


async def on_tracking_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    if not query:
        return ConversationHandler.END
    await query.answer()

    d: DraftSession | None = context.user_data.get(UD_DRAFT)
    if not d:
        await query.edit_message_text("目前沒有進行中的活動。請用 /menu 重新開始。")
        return ConversationHandler.END

    tz, fmt = _time_cfg(context)
    action = (query.data or "").split(":", 1)[1] if (query.data or "").startswith(f"{CB_TRK}:") else ""

    if action == "end":
        d.end_ts = utc_ts_now()
        context.user_data[UD_DRAFT] = d
        await query.edit_message_text(text=_render_review_text(d, tz, fmt), reply_markup=build_tracking_review_kb())
        return ConversationHandler.END

    if action == "edit_start":
        context.user_data[UD_EDIT_TARGET] = "start"
        await query.edit_message_text(
            "請輸入新的開始時間：\n"
            "格式支援：\n"
            "1) HH:MM（預設今天）\n"
            "2) YYYY-MM-DD HH:MM\n"
            "3) YYYY/MM/DD HH:MM\n\n"
            "例如：14:30 或 2026-02-16 14:30"
        )
        return EDIT_START

    if action == "edit_end":
        context.user_data[UD_EDIT_TARGET] = "end"
        await query.edit_message_text(
            "請輸入新的結束時間：\n"
            "格式支援：\n"
            "1) HH:MM（預設今天）\n"
            "2) YYYY-MM-DD HH:MM\n"
            "3) YYYY/MM/DD HH:MM\n\n"
            "例如：16:05 或 2026-02-16 16:05"
        )
        return EDIT_END

    if action == "edit_note":
        context.user_data[UD_EDIT_TARGET] = "note"
        await query.edit_message_text("請輸入備註內容（可直接打一段文字）。\n\n輸入後會回到確認畫面。")
        return EDIT_NOTE

    if action == "edit_activity":
        # Turn on edit-activity mode and show root menu (handled by menu.py)
        context.user_data[UD_EDIT_ACTIVITY_MODE] = True
        context.user_data[UD_MENU_PARENT_ID] = None

        # We reuse menu.py's menu rendering by calling its helper via cmd_menu
        from .menu import cmd_menu
        await cmd_menu(update, context)
        return ConversationHandler.END

    if action == "confirm":
        if d.end_ts is None:
            d.end_ts = utc_ts_now()

        db_path = context.bot_data["db_path"]
        settings = context.bot_data["settings"]
        timezone = settings["app"]["timezone"]

        ensure_user(db_path, d.telegram_user_id, timezone)

        session_id = insert_session(
            db_path,
            SessionDraft(
                telegram_user_id=d.telegram_user_id,
                activity_type_id=d.activity_type_id,
                start_ts=d.start_ts,
                end_ts=d.end_ts,
                note=d.note,
            ),
        )

        context.user_data.pop(UD_DRAFT, None)
        context.user_data.pop(UD_EDIT_ACTIVITY_MODE, None)

        await query.edit_message_text(f"✅ 已存檔（session_id={session_id}）\n\n你可以用 /menu 開始下一個活動。")
        return ConversationHandler.END

    if action == "discard":
        context.user_data.pop(UD_DRAFT, None)
        context.user_data.pop(UD_EDIT_ACTIVITY_MODE, None)
        await query.edit_message_text("🗑 已丟棄（未存檔）。\n\n你可以用 /menu 重新開始。")
        return ConversationHandler.END

    # default re-render
    if d.end_ts:
        await query.edit_message_text(text=_render_review_text(d, tz, fmt), reply_markup=build_tracking_review_kb())
    else:
        await query.edit_message_text(text=_render_active_text(d, tz, fmt), reply_markup=build_tracking_active_kb())
    return ConversationHandler.END


async def on_edit_start_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    d: DraftSession | None = context.user_data.get(UD_DRAFT)
    if not d or not update.message:
        return ConversationHandler.END

    tz, fmt = _time_cfg(context)
    try:
        d.start_ts = parse_user_datetime_to_utc_ts(update.message.text, tz)
    except Exception:
        await update.message.reply_text("❌ 時間格式不正確。請再輸入一次，例如：14:30 或 2026-02-16 14:30")
        return EDIT_START

    context.user_data[UD_DRAFT] = d
    if d.end_ts:
        await update.message.reply_text(_render_review_text(d, tz, fmt), reply_markup=build_tracking_review_kb())
    else:
        await update.message.reply_text(_render_active_text(d, tz, fmt), reply_markup=build_tracking_active_kb())
    return ConversationHandler.END


async def on_edit_end_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    d: DraftSession | None = context.user_data.get(UD_DRAFT)
    if not d or not update.message:
        return ConversationHandler.END

    tz, fmt = _time_cfg(context)
    try:
        d.end_ts = parse_user_datetime_to_utc_ts(update.message.text, tz)
    except Exception:
        await update.message.reply_text("❌ 時間格式不正確。請再輸入一次，例如：16:05 或 2026-02-16 16:05")
        return EDIT_END

    context.user_data[UD_DRAFT] = d
    await update.message.reply_text(_render_review_text(d, tz, fmt), reply_markup=build_tracking_review_kb())
    return ConversationHandler.END


async def on_edit_note_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    d: DraftSession | None = context.user_data.get(UD_DRAFT)
    if not d or not update.message:
        return ConversationHandler.END

    note = (update.message.text or "").strip()
    d.note = note if note else None
    context.user_data[UD_DRAFT] = d

    tz, fmt = _time_cfg(context)
    await update.message.reply_text(_render_review_text(d, tz, fmt), reply_markup=build_tracking_review_kb())
    return ConversationHandler.END