from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from telegram import Update
from telegram.error import BadRequest
from telegram.ext import (
    CallbackQueryHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)

from ..services.quote_service import pick_quote
from ..services.time_service import parse_user_datetime_to_utc_ts, utc_ts_now, utc_ts_to_local_str
from ..store.repos.segment_repo import SegmentDraft, replace_segments
from ..store.repos.session_attribute_repo import SessionAttributeDraft, replace_session_attributes
from ..store.repos.session_repo import (
    SessionDraft,
    create_session,
    delete_session,
    finalize_session,
    get_session_code,
    update_session_status,
)
from ..store.repos.user_repo import ensure_user
from ..ui.chat_cleanup import safe_delete_user_message, safe_edit_ui_message, set_ui_message
from ..ui.keyboards import (
    CB_TRK,
    build_attribute_list_kb,
    build_attribute_multi_select_kb,
    build_break_editor_kb,
    build_breaks_manage_kb,
    build_tracking_active_kb,
    build_tracking_review_kb,
    get_attributes_for_id,
)


EDIT_START, EDIT_END, EDIT_NOTE, EDIT_ATTR_TEXT, BR_EDIT_START, BR_EDIT_END, BR_ADD_START, BR_ADD_END = range(8)

UD_DRAFT_STACK = "draft_stack"
UD_EDIT_ACTIVITY_MODE = "edit_activity_mode"
UD_SUB_ACTIVITY_MODE = "sub_activity_mode"
UD_SWITCH_MODE = "switch_mode"
UD_SWITCH_PARENT_SESSION_ID = "switch_parent_session_id"
UD_SWITCH_PARENT_LABEL = "switch_parent_label"
UD_ATTR_KEY = "attr_edit_key"
UD_BR_INDEX = "break_edit_index"
UD_BR_ADD_TEMP_START = "break_add_temp_start"
UD_TRK_UI = "tracking_ui_message"


@dataclass
class LocalSegment:
    segment_type: str
    start_ts: int
    end_ts: Optional[int] = None


@dataclass
class DraftSession:
    session_id: int
    telegram_user_id: int
    activity_type_id: str
    activity_label: str
    start_ts: int
    end_ts: Optional[int] = None
    note: Optional[str] = None
    parent_session_id: Optional[int] = None
    parent_activity_label: Optional[str] = None
    segments: list[LocalSegment] = field(default_factory=list)
    attributes: dict[str, Any] = field(default_factory=dict)


def _time_cfg(context: ContextTypes.DEFAULT_TYPE) -> tuple[str, str]:
    settings = context.bot_data["settings"]
    return settings["app"]["timezone"], settings["ui"]["time_format"]


def _draft_stack(context: ContextTypes.DEFAULT_TYPE) -> list[DraftSession]:
    return list(context.user_data.get(UD_DRAFT_STACK) or [])


def _set_draft_stack(context: ContextTypes.DEFAULT_TYPE, stack: list[DraftSession]) -> None:
    context.user_data[UD_DRAFT_STACK] = stack


def _current_draft(context: ContextTypes.DEFAULT_TYPE) -> DraftSession | None:
    stack = _draft_stack(context)
    return stack[-1] if stack else None


def _parent_draft(context: ContextTypes.DEFAULT_TYPE) -> DraftSession | None:
    stack = _draft_stack(context)
    return stack[-2] if len(stack) >= 2 else None


def _replace_current_draft(context: ContextTypes.DEFAULT_TYPE, draft: DraftSession) -> None:
    stack = _draft_stack(context)
    if not stack:
        return
    stack[-1] = draft
    _set_draft_stack(context, stack)


def _replace_parent_draft(context: ContextTypes.DEFAULT_TYPE, draft: DraftSession) -> None:
    stack = _draft_stack(context)
    if len(stack) < 2:
        return
    stack[-2] = draft
    _set_draft_stack(context, stack)


def _pop_current_draft(context: ContextTypes.DEFAULT_TYPE) -> DraftSession | None:
    stack = _draft_stack(context)
    if not stack:
        return None
    draft = stack.pop()
    _set_draft_stack(context, stack)
    return draft


def _is_work(draft: DraftSession) -> bool:
    return draft.activity_type_id == "work"


def _pause_segment_type(draft: DraftSession) -> str:
    return "break" if _is_work(draft) else "pause"


def _has_open_pause(draft: DraftSession) -> bool:
    return bool(draft.segments) and draft.segments[-1].end_ts is None


def _pause_label(draft: DraftSession) -> str:
    return "休息" if _is_work(draft) else "暫停"


def _activity_attr_defs(context: ContextTypes.DEFAULT_TYPE, activity_type_id: str) -> list[dict[str, Any]]:
    tree = context.bot_data["activities"]["menu"]
    return get_attributes_for_id(tree, activity_type_id)


def _has_attributes(context: ContextTypes.DEFAULT_TYPE, draft: DraftSession) -> bool:
    return bool(_activity_attr_defs(context, draft.activity_type_id))


def _prune_attrs(context: ContextTypes.DEFAULT_TYPE, draft: DraftSession) -> None:
    valid_keys = {attr["key"] for attr in _activity_attr_defs(context, draft.activity_type_id)}
    draft.attributes = {k: v for k, v in draft.attributes.items() if k in valid_keys}


def _format_attribute_value(value: Any) -> str:
    if isinstance(value, list):
        return "、".join(sorted(str(v) for v in value)) if value else "（未選）"
    text = str(value).strip()
    return text if text else "（未填）"


def _render_segments_lines(draft: DraftSession, tz: str, fmt: str) -> list[str]:
    label = _pause_label(draft)
    if not draft.segments:
        return [f"{label}段：0 段"]
    lines = [f"{label}段：{len(draft.segments)} 段"]
    for i, seg in enumerate(draft.segments, start=1):
        start_local = utc_ts_to_local_str(seg.start_ts, tz, fmt)
        end_local = utc_ts_to_local_str(seg.end_ts, tz, fmt) if seg.end_ts else "（未結束）"
        lines.append(f"  {i}. {start_local} ~ {end_local}")
    return lines


def _render_attributes_lines(context: ContextTypes.DEFAULT_TYPE, draft: DraftSession) -> list[str]:
    attr_defs = _activity_attr_defs(context, draft.activity_type_id)
    if not attr_defs:
        return []

    lines = ["屬性："]
    for attr in attr_defs:
        value = draft.attributes.get(attr["key"])
        lines.append(f"  - {attr['label']}：{_format_attribute_value(value)}")
    return lines


def _review_kb(context: ContextTypes.DEFAULT_TYPE, draft: DraftSession):
    return build_tracking_review_kb(
        is_work=_is_work(draft),
        is_strength=draft.activity_type_id == "strength",
        has_attributes=_has_attributes(context, draft),
    )


async def _safe_edit_message(query, text: str, reply_markup=None) -> None:
    try:
        await query.edit_message_text(text=text, reply_markup=reply_markup)
    except BadRequest as exc:
        if "Message is not modified" not in str(exc):
            raise


async def _safe_edit_ui(context: ContextTypes.DEFAULT_TYPE, text: str, reply_markup=None) -> bool:
    return await safe_edit_ui_message(context, UD_TRK_UI, text=text, reply_markup=reply_markup)


def _render_segments_manage_text(draft: DraftSession, tz: str, fmt: str) -> str:
    lines = [f"⏸ {_pause_label(draft)}段管理"]
    lines.extend(_render_segments_lines(draft, tz, fmt))
    lines.append("")
    lines.append("選擇一段來編輯，或新增一段。")
    return "\n".join(lines)


def _render_segment_editor_text(draft: DraftSession, idx: int, tz: str, fmt: str) -> str:
    label = _pause_label(draft)
    if idx < 0 or idx >= len(draft.segments):
        return f"⏸ {label}段編輯\n\n（找不到該段）"
    seg = draft.segments[idx]
    start_local = utc_ts_to_local_str(seg.start_ts, tz, fmt)
    end_local = utc_ts_to_local_str(seg.end_ts, tz, fmt) if seg.end_ts else "（未結束）"
    return (
        f"⏸ {label}段編輯（第 {idx + 1} 段）\n"
        f"開始：{start_local}\n"
        f"結束：{end_local}\n\n"
        "你可以修改開始/結束時間，或刪除此段。"
    )


def _render_active_text(context: ContextTypes.DEFAULT_TYPE, draft: DraftSession, tz: str, fmt: str) -> str:
    start_local = utc_ts_to_local_str(draft.start_ts, tz, fmt)
    lines = [
        "🟢 活動進行中" if not _has_open_pause(draft) else "⏸ 活動已暫停",
        f"活動：{draft.activity_label}",
        f"開始：{start_local}",
    ]
    if draft.parent_activity_label:
        lines.append(f"父活動：{draft.parent_activity_label}")
    if _has_open_pause(draft):
        pause_start = utc_ts_to_local_str(draft.segments[-1].start_ts, tz, fmt)
        lines.append(f"{_pause_label(draft)}開始：{pause_start}")
    if draft.note:
        lines.append(f"備註：{draft.note}")
    attr_lines = _render_attributes_lines(context, draft)
    if attr_lines:
        lines.append("")
        lines.extend(attr_lines)
    lines.append("")
    lines.append("你可以暫停、切換到其他活動，或新增這段活動的子活動。")
    return "\n".join(lines)


def _render_review_text(context: ContextTypes.DEFAULT_TYPE, draft: DraftSession, tz: str, fmt: str) -> str:
    start_local = utc_ts_to_local_str(draft.start_ts, tz, fmt)
    end_local = utc_ts_to_local_str(draft.end_ts or draft.start_ts, tz, fmt) if draft.end_ts else "（未設定）"
    lines = [
        "🧾 活動確認",
        f"活動：{draft.activity_label}",
        f"開始：{start_local}",
        f"結束：{end_local}",
    ]
    if draft.parent_activity_label:
        lines.append(f"父活動：{draft.parent_activity_label}")
    lines.extend(_render_segments_lines(draft, tz, fmt))
    attr_lines = _render_attributes_lines(context, draft)
    if attr_lines:
        lines.append("")
        lines.extend(attr_lines)
    lines.extend(["", f"備註：{draft.note or '（無）'}", "", ""])
    return "\n".join(lines)


def _render_attr_editor_text(attr_def: dict[str, Any], draft: DraftSession) -> str:
    value = draft.attributes.get(attr_def["key"])
    return (
        f"🏷 {attr_def['label']}\n\n"
        f"目前值：{_format_attribute_value(value)}\n\n"
        "請選擇或輸入新的值。"
    )


def _validate_draft(draft: DraftSession) -> str | None:
    if draft.end_ts is not None and draft.end_ts < draft.start_ts:
        return "結束時間不能早於開始時間。"

    if draft.end_ts is None:
        return None

    intervals: list[tuple[int, int]] = []
    for seg in draft.segments:
        if seg.end_ts is None:
            return f"{_pause_label(draft)}段還沒結束。"
        if seg.end_ts <= seg.start_ts:
            return f"{_pause_label(draft)}段的結束時間必須晚於開始時間。"
        if seg.start_ts < draft.start_ts or seg.end_ts > draft.end_ts:
            return f"{_pause_label(draft)}段必須落在活動期間內。"
        intervals.append((seg.start_ts, seg.end_ts))

    intervals.sort()
    for i in range(1, len(intervals)):
        if intervals[i][0] < intervals[i - 1][1]:
            return f"{_pause_label(draft)}段不可重疊。"
    return None


def _segments_payload(draft: DraftSession) -> list[SegmentDraft]:
    return [
        SegmentDraft(
            session_id=draft.session_id,
            segment_type=seg.segment_type,
            start_ts=seg.start_ts,
            end_ts=seg.end_ts,
        )
        for seg in draft.segments
    ]


def _attributes_payload(draft: DraftSession) -> list[SessionAttributeDraft]:
    attrs: list[SessionAttributeDraft] = []
    for key, value in draft.attributes.items():
        if isinstance(value, list):
            for item in sorted(str(v) for v in value if str(v).strip()):
                attrs.append(SessionAttributeDraft(session_id=draft.session_id, attr_key=key, attr_value=item))
        else:
            text = str(value).strip()
            if text:
                attrs.append(SessionAttributeDraft(session_id=draft.session_id, attr_key=key, attr_value=text))
    return attrs


def _persist_closed_draft(context: ContextTypes.DEFAULT_TYPE, draft: DraftSession) -> None:
    finalize_session(
        context.bot_data["db_path"],
        SessionDraft(
            session_id=draft.session_id,
            telegram_user_id=draft.telegram_user_id,
            activity_type_id=draft.activity_type_id,
            start_ts=draft.start_ts,
            end_ts=draft.end_ts,
            note=draft.note,
            parent_session_id=draft.parent_session_id,
        ),
    )
    replace_segments(context.bot_data["db_path"], draft.session_id, _segments_payload(draft))
    replace_session_attributes(context.bot_data["db_path"], draft.session_id, _attributes_payload(draft))


def _start_pause(draft: DraftSession, ts: int) -> None:
    if _has_open_pause(draft):
        return
    draft.segments.append(LocalSegment(segment_type=_pause_segment_type(draft), start_ts=ts))


def _end_pause(draft: DraftSession, ts: int) -> None:
    if not _has_open_pause(draft):
        return
    draft.segments[-1].end_ts = ts


def _clear_modes(context: ContextTypes.DEFAULT_TYPE) -> None:
    for key in (
        UD_EDIT_ACTIVITY_MODE,
        UD_SUB_ACTIVITY_MODE,
        UD_SWITCH_MODE,
        UD_SWITCH_PARENT_SESSION_ID,
        UD_SWITCH_PARENT_LABEL,
        UD_ATTR_KEY,
    ):
        context.user_data.pop(key, None)


async def _send_quote_if_any(update: Update, context: ContextTypes.DEFAULT_TYPE, activity_type_id: str) -> None:
    root: Path | None = context.bot_data.get("root")
    settings: dict = context.bot_data.get("settings") or {}
    if not root:
        return

    cat = None
    if activity_type_id == "work":
        cat = "work"
    elif activity_type_id in {"workout", "strength", "cardio"}:
        cat = "workout"
    elif activity_type_id in {"fun", "social", "pc_games"}:
        cat = "fun"
    elif activity_type_id in {"growth", "piano", "drawing", "cooking", "writing", "personal_dev", "job_search", "video_edit"}:
        cat = "growth"
    if not cat:
        return

    qp = pick_quote(root, settings, cat)
    if not qp or not update.effective_chat:
        return

    try:
        await context.bot.send_message(chat_id=update.effective_chat.id, text=f"💬 {qp.text}")
    except Exception:
        return


async def _render_current(update: Update, context: ContextTypes.DEFAULT_TYPE, draft: DraftSession) -> None:
    q = update.callback_query
    if not q:
        return
    if q.message:
        set_ui_message(context, UD_TRK_UI, q.message.chat_id, q.message.message_id)
    tz, fmt = _time_cfg(context)
    await q.edit_message_text(
        text=_render_active_text(context, draft, tz, fmt),
        reply_markup=build_tracking_active_kb(is_work=_is_work(draft), is_paused=_has_open_pause(draft)),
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

    current = _current_draft(context)

    if context.user_data.get(UD_EDIT_ACTIVITY_MODE):
        if not current:
            _clear_modes(context)
            await query.edit_message_text("目前沒有可編輯的活動。請用 /menu 重新開始。")
            return
        current.activity_type_id = activity_type_id
        current.activity_label = activity_label
        _prune_attrs(context, current)
        _replace_current_draft(context, current)
        context.user_data.pop(UD_EDIT_ACTIVITY_MODE, None)
        tz, fmt = _time_cfg(context)
        text = _render_review_text(context, current, tz, fmt) if current.end_ts else _render_active_text(context, current, tz, fmt)
        markup = _review_kb(context, current) if current.end_ts else build_tracking_active_kb(is_work=_is_work(current), is_paused=_has_open_pause(current))
        await query.edit_message_text(text=text, reply_markup=markup)
        return

    if current and not context.user_data.get(UD_SUB_ACTIVITY_MODE) and not context.user_data.get(UD_SWITCH_MODE):
        await query.edit_message_text(
            "目前已經有活動進行中。請先結束、暫停後新增子活動，或使用切換活動。",
            reply_markup=build_tracking_active_kb(is_work=_is_work(current), is_paused=_has_open_pause(current)),
        )
        return

    tz = context.bot_data["settings"]["app"]["timezone"]
    db_path = context.bot_data["db_path"]
    user_id = query.from_user.id
    ensure_user(db_path, user_id, tz)

    parent_session_id = None
    parent_label = None
    if context.user_data.get(UD_SUB_ACTIVITY_MODE):
        parent = _current_draft(context)
        if not parent:
            _clear_modes(context)
            await query.edit_message_text("目前沒有可掛載子活動的父活動。")
            return
        if not _has_open_pause(parent):
            _start_pause(parent, utc_ts_now())
            update_session_status(db_path, parent.session_id, "paused")
            _replace_current_draft(context, parent)
        parent_session_id = parent.session_id
        parent_label = parent.activity_label
        context.user_data.pop(UD_SUB_ACTIVITY_MODE, None)
    elif context.user_data.get(UD_SWITCH_MODE):
        parent_session_id = context.user_data.pop(UD_SWITCH_PARENT_SESSION_ID, None)
        parent_label = context.user_data.pop(UD_SWITCH_PARENT_LABEL, None)
        context.user_data.pop(UD_SWITCH_MODE, None)

    new_draft = DraftSession(
        session_id=0,
        telegram_user_id=user_id,
        activity_type_id=activity_type_id,
        activity_label=activity_label,
        start_ts=utc_ts_now(),
        parent_session_id=parent_session_id,
        parent_activity_label=parent_label,
    )
    new_draft.session_id = create_session(
        db_path,
        SessionDraft(
            session_id=None,
            telegram_user_id=user_id,
            activity_type_id=activity_type_id,
            start_ts=new_draft.start_ts,
            end_ts=None,
            note=None,
            parent_session_id=parent_session_id,
        ),
    )

    stack = _draft_stack(context)
    stack.append(new_draft)
    _set_draft_stack(context, stack)
    await _send_quote_if_any(update, context, activity_type_id)
    await _render_current(update, context, new_draft)


def build_conversation_handler() -> ConversationHandler:
    return ConversationHandler(
        entry_points=[CallbackQueryHandler(on_tracking_callback, pattern=f"^{CB_TRK}:")],
        states={
            EDIT_START: [MessageHandler(filters.TEXT & ~filters.COMMAND, on_edit_start_input)],
            EDIT_END: [MessageHandler(filters.TEXT & ~filters.COMMAND, on_edit_end_input)],
            EDIT_NOTE: [MessageHandler(filters.TEXT & ~filters.COMMAND, on_edit_note_input)],
            EDIT_ATTR_TEXT: [MessageHandler(filters.TEXT & ~filters.COMMAND, on_edit_attr_text_input)],
            BR_EDIT_START: [MessageHandler(filters.TEXT & ~filters.COMMAND, on_break_edit_start_input)],
            BR_EDIT_END: [MessageHandler(filters.TEXT & ~filters.COMMAND, on_break_edit_end_input)],
            BR_ADD_START: [MessageHandler(filters.TEXT & ~filters.COMMAND, on_break_add_start_input)],
            BR_ADD_END: [MessageHandler(filters.TEXT & ~filters.COMMAND, on_break_add_end_input)],
        },
        fallbacks=[CallbackQueryHandler(on_tracking_callback, pattern=f"^{CB_TRK}:")],
        allow_reentry=True,
    )


async def on_tracking_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    if not query:
        return ConversationHandler.END
    await query.answer()
    if query.message:
        set_ui_message(context, UD_TRK_UI, query.message.chat_id, query.message.message_id)

    draft = _current_draft(context)
    if not draft:
        await query.edit_message_text("目前沒有進行中的活動。請用 /menu 重新開始。")
        return ConversationHandler.END

    tz, fmt = _time_cfg(context)
    db_path = context.bot_data["db_path"]
    action = (query.data or "").split(":", 1)[1] if (query.data or "").startswith(f"{CB_TRK}:") else ""

    if action == "pause":
        if not _has_open_pause(draft):
            _start_pause(draft, utc_ts_now())
            update_session_status(db_path, draft.session_id, "paused")
            _replace_current_draft(context, draft)
        await _render_current(update, context, draft)
        return ConversationHandler.END

    if action == "resume":
        if _has_open_pause(draft):
            _end_pause(draft, utc_ts_now())
            update_session_status(db_path, draft.session_id, "active")
            _replace_current_draft(context, draft)
        await _render_current(update, context, draft)
        return ConversationHandler.END

    if action == "open_other":
        if not _has_open_pause(draft):
            _start_pause(draft, utc_ts_now())
            update_session_status(db_path, draft.session_id, "paused")
            _replace_current_draft(context, draft)
        context.user_data[UD_SUB_ACTIVITY_MODE] = True
        from .menu import cmd_menu
        await cmd_menu(update, context)
        return ConversationHandler.END

    if action == "switch":
        if draft.end_ts is None:
            draft.end_ts = utc_ts_now()
        if _has_open_pause(draft):
            _end_pause(draft, draft.end_ts)
        err = _validate_draft(draft)
        if err:
            await query.edit_message_text(f"❌ 目前無法切換活動：{err}")
            return ConversationHandler.END

        _persist_closed_draft(context, draft)
        _pop_current_draft(context)

        parent = _current_draft(context)
        context.user_data[UD_SWITCH_MODE] = True
        context.user_data[UD_SWITCH_PARENT_SESSION_ID] = parent.session_id if parent else None
        context.user_data[UD_SWITCH_PARENT_LABEL] = parent.activity_label if parent else None

        from .menu import cmd_menu
        await cmd_menu(update, context)
        return ConversationHandler.END

    if action == "end":
        if draft.end_ts is None:
            draft.end_ts = utc_ts_now()
        if _has_open_pause(draft):
            _end_pause(draft, draft.end_ts)
        _replace_current_draft(context, draft)
        await _safe_edit_message(query, _render_review_text(context, draft, tz, fmt), reply_markup=_review_kb(context, draft))
        return ConversationHandler.END

    if action == "edit_start":
        await query.edit_message_text(
            "請輸入新的開始時間：\n"
            "1) HH:MM（預設今天）\n"
            "2) YYYY-MM-DD HH:MM\n"
            "3) YYYY/MM/DD HH:MM"
        )
        return EDIT_START

    if action == "edit_end":
        await query.edit_message_text(
            "請輸入新的結束時間：\n"
            "1) HH:MM（預設今天）\n"
            "2) YYYY-MM-DD HH:MM\n"
            "3) YYYY/MM/DD HH:MM"
        )
        return EDIT_END

    if action == "edit_note":
        await query.edit_message_text("請輸入備註內容。")
        return EDIT_NOTE

    if action == "edit_activity":
        context.user_data[UD_EDIT_ACTIVITY_MODE] = True
        from .menu import cmd_menu
        await cmd_menu(update, context)
        return ConversationHandler.END

    if action == "breaks_manage":
        await _safe_edit_message(
            query,
            _render_segments_manage_text(draft, tz, fmt),
            reply_markup=build_breaks_manage_kb(len(draft.segments), _pause_label(draft)),
        )
        return ConversationHandler.END

    if action == "br_back_review":
        await _safe_edit_message(query, _render_review_text(context, draft, tz, fmt), reply_markup=_review_kb(context, draft))
        return ConversationHandler.END

    if action == "br_back_list":
        await _safe_edit_message(
            query,
            _render_segments_manage_text(draft, tz, fmt),
            reply_markup=build_breaks_manage_kb(len(draft.segments), _pause_label(draft)),
        )
        return ConversationHandler.END

    if action.startswith("br_sel:"):
        idx = int(action.split(":", 1)[1])
        context.user_data[UD_BR_INDEX] = idx
        await _safe_edit_message(
            query,
            _render_segment_editor_text(draft, idx, tz, fmt),
            reply_markup=build_break_editor_kb(idx, _pause_label(draft)),
        )
        return ConversationHandler.END

    if action.startswith("br_del:"):
        idx = int(action.split(":", 1)[1])
        if 0 <= idx < len(draft.segments):
            draft.segments.pop(idx)
            _replace_current_draft(context, draft)
        context.user_data.pop(UD_BR_INDEX, None)
        await _safe_edit_message(
            query,
            _render_segments_manage_text(draft, tz, fmt),
            reply_markup=build_breaks_manage_kb(len(draft.segments), _pause_label(draft)),
        )
        return ConversationHandler.END

    if action.startswith("br_edit_start:"):
        idx = int(action.split(":", 1)[1])
        context.user_data[UD_BR_INDEX] = idx
        await _safe_edit_message(
            query,
            f"請輸入這段{_pause_label(draft)}的新開始時間：\n格式支援：HH:MM / YYYY-MM-DD HH:MM / YYYY/MM/DD HH:MM",
        )
        return BR_EDIT_START

    if action.startswith("br_edit_end:"):
        idx = int(action.split(":", 1)[1])
        context.user_data[UD_BR_INDEX] = idx
        await _safe_edit_message(
            query,
            f"請輸入這段{_pause_label(draft)}的新結束時間：\n格式支援：HH:MM / YYYY-MM-DD HH:MM / YYYY/MM/DD HH:MM",
        )
        return BR_EDIT_END

    if action == "br_add":
        context.user_data.pop(UD_BR_ADD_TEMP_START, None)
        await _safe_edit_message(
            query,
            f"➕ 新增{_pause_label(draft)}段\n\n請輸入開始時間：\n格式支援：HH:MM / YYYY-MM-DD HH:MM / YYYY/MM/DD HH:MM",
        )
        return BR_ADD_START

    if action == "edit_attributes":
        attr_defs = _activity_attr_defs(context, draft.activity_type_id)
        if not attr_defs:
            await _safe_edit_message(query, _render_review_text(context, draft, tz, fmt), reply_markup=_review_kb(context, draft))
            return ConversationHandler.END
        await _safe_edit_message(query, "🏷 請選擇要編輯的屬性：", reply_markup=build_attribute_list_kb(attr_defs))
        return ConversationHandler.END

    if action == "attr_back_review":
        await _safe_edit_message(query, _render_review_text(context, draft, tz, fmt), reply_markup=_review_kb(context, draft))
        return ConversationHandler.END

    if action == "attr_back_list":
        await _safe_edit_message(query, "🏷 請選擇要編輯的屬性：", reply_markup=build_attribute_list_kb(_activity_attr_defs(context, draft.activity_type_id)))
        return ConversationHandler.END

    if action.startswith("attr_pick:"):
        attr_key = action.split(":", 1)[1]
        attr_defs = {attr["key"]: attr for attr in _activity_attr_defs(context, draft.activity_type_id)}
        attr_def = attr_defs.get(attr_key)
        if not attr_def:
            return ConversationHandler.END
        context.user_data[UD_ATTR_KEY] = attr_key
        if attr_def.get("type") == "multi_select":
            selected = set(draft.attributes.get(attr_key) or [])
            await _safe_edit_message(
                query,
                _render_attr_editor_text(attr_def, draft),
                reply_markup=build_attribute_multi_select_kb(attr_key, attr_def["label"], list(attr_def.get("options") or []), selected),
            )
            return ConversationHandler.END
        await _safe_edit_message(query, f"🏷 {attr_def['label']}\n\n請直接輸入內容。")
        return EDIT_ATTR_TEXT

    if action.startswith("attr_toggle:"):
        _, attr_key, option = action.split(":", 2)
        current_values = set(draft.attributes.get(attr_key) or [])
        if option in current_values:
            current_values.remove(option)
        else:
            current_values.add(option)
        draft.attributes[attr_key] = sorted(current_values)
        _replace_current_draft(context, draft)

        attr_defs = {attr["key"]: attr for attr in _activity_attr_defs(context, draft.activity_type_id)}
        attr_def = attr_defs[attr_key]
        await _safe_edit_message(
            query,
            _render_attr_editor_text(attr_def, draft),
            reply_markup=build_attribute_multi_select_kb(attr_key, attr_def["label"], list(attr_def.get("options") or []), current_values),
        )
        return ConversationHandler.END

    if action.startswith("attr_done:"):
        await _safe_edit_message(query, "🏷 請選擇要編輯的屬性：", reply_markup=build_attribute_list_kb(_activity_attr_defs(context, draft.activity_type_id)))
        return ConversationHandler.END

    if action == "confirm":
        if draft.end_ts is None:
            draft.end_ts = utc_ts_now()
        if _has_open_pause(draft):
            _end_pause(draft, draft.end_ts)
        err = _validate_draft(draft)
        if err:
            await _safe_edit_message(query, f"❌ 無法存檔：{err}", reply_markup=_review_kb(context, draft))
            return ConversationHandler.END

        _persist_closed_draft(context, draft)
        _pop_current_draft(context)

        parent = _current_draft(context)
        if parent:
            _end_pause(parent, draft.end_ts)
            update_session_status(db_path, parent.session_id, "active")
            _replace_current_draft(context, parent)
            await query.edit_message_text(_render_active_text(context, parent, tz, fmt), reply_markup=build_tracking_active_kb(is_work=_is_work(parent), is_paused=_has_open_pause(parent)))
            return ConversationHandler.END

        _clear_modes(context)
        session_code = get_session_code(db_path, draft.session_id) or str(draft.session_id)
        await query.edit_message_text(f"✅ 已存檔（session={session_code}）\n\n你可以用 /menu 開始下一個活動。")
        return ConversationHandler.END

    if action == "discard":
        delete_session(db_path, draft.session_id)
        _pop_current_draft(context)
        parent = _current_draft(context)
        if parent:
            _end_pause(parent, utc_ts_now())
            update_session_status(db_path, parent.session_id, "active")
            _replace_current_draft(context, parent)
            await query.edit_message_text(_render_active_text(context, parent, tz, fmt), reply_markup=build_tracking_active_kb(is_work=_is_work(parent), is_paused=_has_open_pause(parent)))
            return ConversationHandler.END

        _clear_modes(context)
        await query.edit_message_text("🗑 已丟棄（未存檔）。\n\n你可以用 /menu 重新開始。")
        return ConversationHandler.END

    await query.edit_message_text(_render_active_text(context, draft, tz, fmt), reply_markup=build_tracking_active_kb(is_work=_is_work(draft), is_paused=_has_open_pause(draft)))
    return ConversationHandler.END


async def on_edit_start_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    draft = _current_draft(context)
    if not draft or not update.message:
        return ConversationHandler.END
    tz, fmt = _time_cfg(context)
    try:
        draft.start_ts = parse_user_datetime_to_utc_ts(update.message.text, tz)
    except Exception:
        await update.message.reply_text("❌ 時間格式不正確。請再試一次，例如：14:30 或 2026-02-16 14:30")
        return EDIT_START
    _replace_current_draft(context, draft)
    text = _render_review_text(context, draft, tz, fmt) if draft.end_ts else _render_active_text(context, draft, tz, fmt)
    markup = _review_kb(context, draft) if draft.end_ts else build_tracking_active_kb(is_work=_is_work(draft), is_paused=_has_open_pause(draft))
    await safe_delete_user_message(update, context)
    if not await _safe_edit_ui(context, text, reply_markup=markup):
        await update.message.reply_text(text, reply_markup=markup)
    return ConversationHandler.END


async def on_edit_end_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    draft = _current_draft(context)
    if not draft or not update.message:
        return ConversationHandler.END
    tz, fmt = _time_cfg(context)
    try:
        draft.end_ts = parse_user_datetime_to_utc_ts(update.message.text, tz)
    except Exception:
        await update.message.reply_text("❌ 時間格式不正確。請再試一次，例如：16:05 或 2026-02-16 16:05")
        return EDIT_END
    _replace_current_draft(context, draft)
    await safe_delete_user_message(update, context)
    text = _render_review_text(context, draft, tz, fmt)
    markup = _review_kb(context, draft)
    if not await _safe_edit_ui(context, text, reply_markup=markup):
        await update.message.reply_text(text, reply_markup=markup)
    return ConversationHandler.END


async def on_edit_note_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    draft = _current_draft(context)
    if not draft or not update.message:
        return ConversationHandler.END
    draft.note = (update.message.text or "").strip() or None
    _replace_current_draft(context, draft)
    tz, fmt = _time_cfg(context)
    text = _render_review_text(context, draft, tz, fmt) if draft.end_ts else _render_active_text(context, draft, tz, fmt)
    markup = _review_kb(context, draft) if draft.end_ts else build_tracking_active_kb(is_work=_is_work(draft), is_paused=_has_open_pause(draft))
    await safe_delete_user_message(update, context)
    if not await _safe_edit_ui(context, text, reply_markup=markup):
        await update.message.reply_text(text, reply_markup=markup)
    return ConversationHandler.END


async def on_edit_attr_text_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    draft = _current_draft(context)
    if not draft or not update.message:
        return ConversationHandler.END

    attr_key = context.user_data.get(UD_ATTR_KEY)
    if not isinstance(attr_key, str):
        return ConversationHandler.END

    draft.attributes[attr_key] = (update.message.text or "").strip()
    _replace_current_draft(context, draft)
    await safe_delete_user_message(update, context)
    text = "🏷 請選擇要編輯的屬性："
    markup = build_attribute_list_kb(_activity_attr_defs(context, draft.activity_type_id))
    if not await _safe_edit_ui(context, text, reply_markup=markup):
        await update.message.reply_text(text, reply_markup=markup)
    return ConversationHandler.END


async def on_break_edit_start_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    draft = _current_draft(context)
    if not draft or not update.message:
        return ConversationHandler.END

    idx = context.user_data.get(UD_BR_INDEX)
    if not isinstance(idx, int) or not (0 <= idx < len(draft.segments)):
        return ConversationHandler.END

    tz, fmt = _time_cfg(context)
    try:
        draft.segments[idx].start_ts = parse_user_datetime_to_utc_ts(update.message.text, tz)
    except Exception:
        await update.message.reply_text("❌ 時間格式不正確。請再試一次，例如：15:10 或 2026-02-16 15:10")
        return BR_EDIT_START

    _replace_current_draft(context, draft)
    await safe_delete_user_message(update, context)
    text = _render_segment_editor_text(draft, idx, tz, fmt)
    markup = build_break_editor_kb(idx, _pause_label(draft))
    if not await _safe_edit_ui(context, text, reply_markup=markup):
        await update.message.reply_text(text, reply_markup=markup)
    return ConversationHandler.END


async def on_break_edit_end_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    draft = _current_draft(context)
    if not draft or not update.message:
        return ConversationHandler.END

    idx = context.user_data.get(UD_BR_INDEX)
    if not isinstance(idx, int) or not (0 <= idx < len(draft.segments)):
        return ConversationHandler.END

    tz, fmt = _time_cfg(context)
    try:
        draft.segments[idx].end_ts = parse_user_datetime_to_utc_ts(update.message.text, tz)
    except Exception:
        await update.message.reply_text("❌ 時間格式不正確。請再試一次，例如：15:25 或 2026-02-16 15:25")
        return BR_EDIT_END

    _replace_current_draft(context, draft)
    await safe_delete_user_message(update, context)
    text = _render_segment_editor_text(draft, idx, tz, fmt)
    markup = build_break_editor_kb(idx, _pause_label(draft))
    if not await _safe_edit_ui(context, text, reply_markup=markup):
        await update.message.reply_text(text, reply_markup=markup)
    return ConversationHandler.END


async def on_break_add_start_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    draft = _current_draft(context)
    if not draft or not update.message:
        return ConversationHandler.END

    tz, _ = _time_cfg(context)
    try:
        start_ts = parse_user_datetime_to_utc_ts(update.message.text, tz)
    except Exception:
        await update.message.reply_text("❌ 時間格式不正確。請再試一次，例如：15:10 或 2026-02-16 15:10")
        return BR_ADD_START

    context.user_data[UD_BR_ADD_TEMP_START] = start_ts
    await safe_delete_user_message(update, context)
    text = f"➕ 新增{_pause_label(draft)}段\n\n請輸入結束時間：\n格式支援：HH:MM / YYYY-MM-DD HH:MM / YYYY/MM/DD HH:MM"
    if not await _safe_edit_ui(context, text):
        await update.message.reply_text(text)
    return BR_ADD_END


async def on_break_add_end_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    draft = _current_draft(context)
    if not draft or not update.message:
        return ConversationHandler.END

    start_ts = context.user_data.get(UD_BR_ADD_TEMP_START)
    if not isinstance(start_ts, int):
        await update.message.reply_text("❌ 新增流程遺失開始時間，請重新新增暫停段。")
        return ConversationHandler.END

    tz, fmt = _time_cfg(context)
    try:
        end_ts = parse_user_datetime_to_utc_ts(update.message.text, tz)
    except Exception:
        await update.message.reply_text("❌ 時間格式不正確。請再試一次，例如：15:25 或 2026-02-16 15:25")
        return BR_ADD_END

    draft.segments.append(LocalSegment(segment_type=_pause_segment_type(draft), start_ts=start_ts, end_ts=end_ts))
    _replace_current_draft(context, draft)
    context.user_data.pop(UD_BR_ADD_TEMP_START, None)
    await safe_delete_user_message(update, context)
    text = _render_segments_manage_text(draft, tz, fmt)
    markup = build_breaks_manage_kb(len(draft.segments), _pause_label(draft))
    if not await _safe_edit_ui(context, text, reply_markup=markup):
        await update.message.reply_text(text, reply_markup=markup)
    return ConversationHandler.END
