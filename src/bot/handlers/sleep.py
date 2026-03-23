from __future__ import annotations

from dataclasses import dataclass

from telegram import Update
from telegram.error import BadRequest
from telegram.ext import ContextTypes

from ..services.time_service import parse_user_datetime_to_utc_ts, utc_ts_now, utc_ts_to_local_str
from ..store.repos.session_repo import SessionDraft, create_session, delete_session, finalize_session, get_session_code
from ..store.repos.user_repo import ensure_user
from ..ui.chat_cleanup import safe_delete_user_message, safe_edit_ui_message, set_ui_message
from ..ui.keyboards import CB_SLEEP, build_sleep_active_kb, build_sleep_review_kb


UD_SLEEP_STATE = "_sleep_state"
UD_SLEEP_DRAFT = "sleep_draft"
UD_SLEEP_UI = "sleep_ui_message"


@dataclass
class SleepDraft:
    session_id: int
    telegram_user_id: int
    start_ts: int
    end_ts: int | None = None
    note: str | None = None


async def _safe_edit_message(query, text: str, reply_markup=None) -> None:
    try:
        await query.edit_message_text(text=text, reply_markup=reply_markup)
    except BadRequest as exc:
        if "Message is not modified" not in str(exc):
            raise


def _render_active_text(draft: SleepDraft, tz: str, fmt: str) -> str:
    lines = [
        "😴 睡眠記錄\n\n"
        f"睡眠時間：{utc_ts_to_local_str(draft.start_ts, tz, fmt)}"
    ]
    if draft.note:
        lines.append(f"備註：{draft.note}")
    lines.extend(["", "按『睡眠』會把睡眠時間更新成現在；按『起床』會進入確認頁。"])
    return "\n".join(lines)


def _render_review_text(draft: SleepDraft, tz: str, fmt: str) -> str:
    return (
        "😴 睡眠確認\n\n"
        f"睡眠時間：{utc_ts_to_local_str(draft.start_ts, tz, fmt)}\n"
        f"起床時間：{utc_ts_to_local_str(draft.end_ts or draft.start_ts, tz, fmt) if draft.end_ts else '（未設定）'}\n"
        f"備註：{draft.note or '（無）'}\n\n"
        "請確認內容後存檔。"
    )


async def start_sleep(update: Update, context: ContextTypes.DEFAULT_TYPE, activity_label: str = "睡眠") -> None:
    query = update.callback_query
    if not query or not query.message:
        return
    await query.answer()

    tz = context.bot_data["settings"]["app"]["timezone"]
    db_path = context.bot_data["db_path"]
    now = utc_ts_now()
    draft: SleepDraft | None = context.user_data.get(UD_SLEEP_DRAFT)
    if not draft:
        ensure_user(db_path, query.from_user.id, tz)
        session_id = create_session(
            db_path,
            SessionDraft(
                session_id=None,
                telegram_user_id=query.from_user.id,
                activity_type_id="sleep",
                start_ts=now,
                end_ts=None,
                note=None,
            ),
        )
        draft = SleepDraft(session_id=session_id, telegram_user_id=query.from_user.id, start_ts=now)
        context.user_data[UD_SLEEP_DRAFT] = draft

    set_ui_message(context, UD_SLEEP_UI, query.message.chat_id, query.message.message_id)
    fmt = context.bot_data["settings"]["ui"]["time_format"]
    await query.edit_message_text(_render_active_text(draft, tz, fmt), reply_markup=build_sleep_active_kb())


async def on_sleep_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query:
        return
    await query.answer()
    if query.message:
        set_ui_message(context, UD_SLEEP_UI, query.message.chat_id, query.message.message_id)

    draft: SleepDraft | None = context.user_data.get(UD_SLEEP_DRAFT)
    if not draft:
        await query.edit_message_text("目前沒有睡眠草稿。請從 /menu 重新開始。")
        return

    tz = context.bot_data["settings"]["app"]["timezone"]
    fmt = context.bot_data["settings"]["ui"]["time_format"]
    db_path = context.bot_data["db_path"]
    action = (query.data or "").split(":", 1)[1]

    if action == "sleep":
        draft.start_ts = utc_ts_now()
        draft.end_ts = None
        context.user_data[UD_SLEEP_DRAFT] = draft
        await _safe_edit_message(query, _render_active_text(draft, tz, fmt), reply_markup=build_sleep_active_kb())
        return

    if action == "wake":
        draft.end_ts = utc_ts_now()
        context.user_data[UD_SLEEP_DRAFT] = draft
        await _safe_edit_message(query, _render_review_text(draft, tz, fmt), reply_markup=build_sleep_review_kb())
        return

    if action == "edit_start":
        context.user_data[UD_SLEEP_STATE] = "await_start"
        await _safe_edit_message(
            query,
            "請輸入新的睡眠時間：\n"
            "1) HH:MM（預設今天）\n"
            "2) YYYY-MM-DD HH:MM\n"
            "3) YYYY/MM/DD HH:MM"
        )
        return

    if action == "edit_end":
        context.user_data[UD_SLEEP_STATE] = "await_end"
        await _safe_edit_message(
            query,
            "請輸入新的起床時間：\n"
            "1) HH:MM（預設今天）\n"
            "2) YYYY-MM-DD HH:MM\n"
            "3) YYYY/MM/DD HH:MM"
        )
        return

    if action == "edit_note":
        context.user_data[UD_SLEEP_STATE] = "await_note"
        await _safe_edit_message(query, "請輸入睡眠備註內容。")
        return

    if action == "confirm":
        if draft.end_ts is None or draft.end_ts < draft.start_ts:
            await _safe_edit_message(query, "❌ 起床時間不能早於睡眠時間。", reply_markup=build_sleep_review_kb())
            return
        finalize_session(
            db_path,
            SessionDraft(
                session_id=draft.session_id,
                telegram_user_id=draft.telegram_user_id,
                activity_type_id="sleep",
                start_ts=draft.start_ts,
                end_ts=draft.end_ts,
                note=draft.note,
            ),
        )
        context.user_data.pop(UD_SLEEP_DRAFT, None)
        context.user_data.pop(UD_SLEEP_STATE, None)
        session_code = get_session_code(db_path, draft.session_id) or str(draft.session_id)
        await _safe_edit_message(
            query,
            f"✅ 已存檔（session={session_code}）\n\n"
            f"睡眠時間：{utc_ts_to_local_str(draft.start_ts, tz, fmt)}\n"
            f"起床時間：{utc_ts_to_local_str(draft.end_ts, tz, fmt)}\n"
            f"備註：{draft.note or '（無）'}\n\n"
            "你可以用 /menu 重新開始。"
        )
        return

    if action == "discard":
        delete_session(db_path, draft.session_id)
        context.user_data.pop(UD_SLEEP_DRAFT, None)
        context.user_data.pop(UD_SLEEP_STATE, None)
        await _safe_edit_message(query, "🗑 已丟棄（未存檔）。\n\n你可以用 /menu 重新開始。")
        return


async def on_sleep_text_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    state = context.user_data.get(UD_SLEEP_STATE)
    if state not in {"await_start", "await_end", "await_note"}:
        return

    draft: SleepDraft | None = context.user_data.get(UD_SLEEP_DRAFT)
    if not draft:
        context.user_data.pop(UD_SLEEP_STATE, None)
        return

    tz = context.bot_data["settings"]["app"]["timezone"]
    fmt = context.bot_data["settings"]["ui"]["time_format"]
    if state == "await_note":
        draft.note = (update.message.text or "").strip() or None
    else:
        try:
            ts = parse_user_datetime_to_utc_ts(update.message.text or "", tz)
        except Exception:
            await update.message.reply_text("❌ 時間格式不正確。請再試一次，例如：23:30 或 2026-03-20 23:30")
            return

        if state == "await_start":
            draft.start_ts = ts
        else:
            draft.end_ts = ts
    context.user_data[UD_SLEEP_DRAFT] = draft
    context.user_data.pop(UD_SLEEP_STATE, None)
    await safe_delete_user_message(update, context)
    text = _render_review_text(draft, tz, fmt) if draft.end_ts else _render_active_text(draft, tz, fmt)
    markup = build_sleep_review_kb() if draft.end_ts else build_sleep_active_kb()
    if not await safe_edit_ui_message(context, UD_SLEEP_UI, text=text, reply_markup=markup):
        await update.message.reply_text(text, reply_markup=markup)
