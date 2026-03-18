from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from telegram import Update
from telegram.error import BadRequest
from telegram.ext import ContextTypes

from ..services.time_service import parse_user_datetime_to_utc_ts, utc_ts_to_local_str
from ..store.repos.record_repo import DailyRecordDraft, insert_daily_record, local_now_utc_ts
from ..store.repos.user_repo import ensure_user
from ..ui.chat_cleanup import safe_delete_message, safe_delete_user_message, safe_edit_ui_message, set_ui_message
from ..ui.keyboards import CB_DAILY, build_daily_record_kb


UD_DAILY_STATE = "_daily_state"
UD_DAILY_DRAFT = "daily_draft"
UD_DAILY_UI = "daily_ui_message"
UD_DAILY_PROMPT = "daily_prompt_message"


@dataclass
class DailyRecordLocalDraft:
    telegram_user_id: int
    record_key: str
    label: str
    record_value: Optional[str] = None
    record_ts: Optional[int] = None
    source_chat_id: Optional[int] = None
    source_message_id: Optional[int] = None


def _render_daily_text(draft: DailyRecordLocalDraft, tz: str, fmt: str, warning: str | None = None) -> str:
    value_text = {
        "1": "有做",
        "0": "沒做",
        None: "（尚未選擇）",
    }[draft.record_value]
    when_text = utc_ts_to_local_str(draft.record_ts or 0, tz, fmt) if draft.record_ts else "（未設定）"

    lines = [
        f"🧾 {draft.label}（日常記錄）",
        "",
        f"結果：{value_text}",
        f"時間：{when_text}",
        "",
        "可以直接在下面選擇結果、修改時間，最後確認存檔。",
    ]
    if warning:
        lines.extend(["", f"⚠️ {warning}"])
    return "\n".join(lines)


def _render_saved_text(draft: DailyRecordLocalDraft, tz: str, fmt: str, row_id: int) -> str:
    value_text = "有做" if draft.record_value == "1" else "沒做"
    when_text = utc_ts_to_local_str(draft.record_ts or 0, tz, fmt) if draft.record_ts else "（未設定）"
    return (
        f"✅ 已存檔（record_id={row_id}）\n\n"
        f"🧾 {draft.label}（日常記錄）\n\n"
        f"結果：{value_text}\n"
        f"時間：{when_text}\n\n"
        "你可以用 /menu 重新開始。"
    )


async def _safe_edit_message(context: ContextTypes.DEFAULT_TYPE, draft: DailyRecordLocalDraft, text: str) -> None:
    await safe_edit_ui_message(
        context,
        UD_DAILY_UI,
        text=text,
        reply_markup=build_daily_record_kb(
            draft.record_key,
            "yes" if draft.record_value == "1" else "no" if draft.record_value == "0" else None,
        ),
    )


async def start_daily_boolean(update: Update, context: ContextTypes.DEFAULT_TYPE, record_key: str, label: str) -> None:
    query = update.callback_query
    if not query or not query.message:
        return
    await query.answer()

    tz = context.bot_data["settings"]["app"]["timezone"]
    draft = DailyRecordLocalDraft(
        telegram_user_id=query.from_user.id,
        record_key=record_key,
        label=label,
        record_ts=local_now_utc_ts(tz),
        source_chat_id=query.message.chat_id,
        source_message_id=query.message.message_id,
    )
    context.user_data[UD_DAILY_DRAFT] = draft
    set_ui_message(context, UD_DAILY_UI, query.message.chat_id, query.message.message_id)
    context.user_data.pop(UD_DAILY_STATE, None)
    fmt = context.bot_data["settings"]["ui"]["time_format"]
    await _safe_edit_message(context, draft, _render_daily_text(draft, tz, fmt))


async def on_daily_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query:
        return
    await query.answer()

    data = query.data or ""
    if not data.startswith(f"{CB_DAILY}:"):
        return

    draft: DailyRecordLocalDraft | None = context.user_data.get(UD_DAILY_DRAFT)
    if not draft:
        await query.edit_message_text("目前沒有可編輯的日常記錄草稿。請從 /menu 重新開始。")
        return

    tz = context.bot_data["settings"]["app"]["timezone"]
    fmt = context.bot_data["settings"]["ui"]["time_format"]
    db_path = context.bot_data["db_path"]

    _, record_key, action = data.split(":", 2)
    if record_key != draft.record_key:
        await query.edit_message_text("這份日常記錄草稿已過期，請重新開始。")
        return

    if action in ("yes", "no"):
        draft.record_value = "1" if action == "yes" else "0"
        context.user_data[UD_DAILY_DRAFT] = draft
        await _safe_edit_message(context, draft, _render_daily_text(draft, tz, fmt))
        return

    if action == "edit_time":
        context.user_data[UD_DAILY_STATE] = "await_time"
        sent = await update.effective_chat.send_message(
            "請輸入新的記錄時間：\n"
            "1) HH:MM（預設今天）\n"
            "2) YYYY-MM-DD HH:MM\n"
            "3) YYYY/MM/DD HH:MM"
        )
        context.user_data[UD_DAILY_PROMPT] = {"chat_id": sent.chat_id, "message_id": sent.message_id}
        return

    if action == "discard":
        context.user_data.pop(UD_DAILY_DRAFT, None)
        context.user_data.pop(UD_DAILY_STATE, None)
        prompt = context.user_data.pop(UD_DAILY_PROMPT, None)
        if isinstance(prompt, dict):
            await safe_delete_message(context, prompt["chat_id"], prompt["message_id"])
        await query.edit_message_text("🗑 已丟棄（未存檔）。\n\n你可以用 /menu 繼續。")
        return

    if action == "confirm":
        if draft.record_value not in {"0", "1"}:
            await _safe_edit_message(context, draft, _render_daily_text(draft, tz, fmt, warning="請先選擇『有做』或『沒做』。"))
            return
        if draft.record_ts is None:
            await _safe_edit_message(context, draft, _render_daily_text(draft, tz, fmt, warning="請先設定記錄時間。"))
            return

        ensure_user(db_path, draft.telegram_user_id, tz)
        row_id = insert_daily_record(
            db_path,
            DailyRecordDraft(
                telegram_user_id=draft.telegram_user_id,
                record_key=draft.record_key,
                record_value=draft.record_value,
                record_ts=draft.record_ts,
            ),
        )

        context.user_data.pop(UD_DAILY_DRAFT, None)
        context.user_data.pop(UD_DAILY_STATE, None)
        prompt = context.user_data.pop(UD_DAILY_PROMPT, None)
        if isinstance(prompt, dict):
            await safe_delete_message(context, prompt["chat_id"], prompt["message_id"])
        await query.edit_message_text(_render_saved_text(draft, tz, fmt, row_id))


async def on_daily_time_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    if context.user_data.get(UD_DAILY_STATE) != "await_time":
        return

    draft: DailyRecordLocalDraft | None = context.user_data.get(UD_DAILY_DRAFT)
    if not draft:
        context.user_data.pop(UD_DAILY_STATE, None)
        return

    tz = context.bot_data["settings"]["app"]["timezone"]
    fmt = context.bot_data["settings"]["ui"]["time_format"]
    try:
        draft.record_ts = parse_user_datetime_to_utc_ts(update.message.text or "", tz)
    except Exception:
        await update.message.reply_text("❌ 時間格式不正確。請再試一次，例如：08:30 或 2026-03-19 08:30")
        return

    context.user_data[UD_DAILY_DRAFT] = draft
    context.user_data.pop(UD_DAILY_STATE, None)
    prompt = context.user_data.pop(UD_DAILY_PROMPT, None)
    if isinstance(prompt, dict):
        await safe_delete_message(context, prompt["chat_id"], prompt["message_id"])
    await safe_delete_user_message(update, context)
    await _safe_edit_message(context, draft, _render_daily_text(draft, tz, fmt))
