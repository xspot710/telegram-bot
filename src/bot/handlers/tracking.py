from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional
from uuid import uuid4

from telegram import Update
from telegram.ext import (
    ContextTypes,
    ConversationHandler,
    CallbackQueryHandler,
    MessageHandler,
    filters,
)

from ..services.time_service import utc_ts_now, utc_ts_to_local_str, parse_user_datetime_to_utc_ts
from ..services.quote_service import pick_quote
from ..ui.keyboards import (
    CB_TRK,
    build_tracking_active_kb,
    build_tracking_review_kb,
    build_strength_muscle_kb,
    build_breaks_manage_kb,
    build_break_editor_kb,
    build_quote_ack_kb,
)
from ..store.repos.user_repo import ensure_user
from ..store.repos.session_repo import SessionDraft, insert_session
from ..store.repos.segment_repo import SegmentDraft, insert_segments
from ..store.repos.tag_repo import TagDraft, insert_tags


# Conversation states
EDIT_START, EDIT_END, EDIT_NOTE, BR_EDIT_START, BR_EDIT_END, BR_ADD_START, BR_ADD_END = range(7)

# drafts
UD_DRAFT = "draft_session"              # normal activity draft (non-work)
UD_WORK_DRAFT = "work_draft_session"    # persistent work draft
UD_CHILD_DRAFT = "child_draft_session"  # child activity while work ongoing

# modes
UD_EDIT_ACTIVITY_MODE = "edit_activity_mode"
UD_SUB_ACTIVITY_MODE = "sub_activity_mode"
UD_MENU_PARENT_ID = "menu_parent_id"

# break edit temp
UD_BR_INDEX = "break_edit_index"
UD_BR_ADD_TEMP_START = "break_add_temp_start"


@dataclass
class BreakDraft:
    start_ts: int
    end_ts: Optional[int] = None


@dataclass
class DraftSession:
    telegram_user_id: int
    activity_type_id: str
    activity_label: str
    start_ts: int
    end_ts: Optional[int] = None
    note: Optional[str] = None

    breaks: list[BreakDraft] = field(default_factory=list)  # work only
    selected_muscles: set[str] = field(default_factory=set)  # strength only

    work_chain_id: Optional[str] = None  # link children to the work session "chain"


def _time_cfg(context: ContextTypes.DEFAULT_TYPE) -> tuple[str, str]:
    settings = context.bot_data["settings"]
    tz = settings["app"]["timezone"]
    fmt = settings["ui"]["time_format"]
    return tz, fmt


def _is_work(d: DraftSession) -> bool:
    return d.activity_type_id == "work"


def _is_strength(d: DraftSession) -> bool:
    return d.activity_type_id == "strength"


def _has_open_break(work: DraftSession) -> bool:
    return bool(work.breaks) and work.breaks[-1].end_ts is None


def _review_kb(d: DraftSession, show_back_to_work: bool = False):
    return build_tracking_review_kb(
        is_work=_is_work(d),
        is_strength=_is_strength(d),
        show_back_to_work=show_back_to_work,
    )


def _render_breaks_lines(d: DraftSession, tz: str, fmt: str) -> list[str]:
    if not d.breaks:
        return ["休息段：0 段"]
    lines = [f"休息段：{len(d.breaks)} 段"]
    for i, b in enumerate(d.breaks, start=1):
        s = utc_ts_to_local_str(b.start_ts, tz, fmt)
        e = utc_ts_to_local_str(b.end_ts, tz, fmt) if b.end_ts else "（未結束）"
        lines.append(f"  {i}. {s} ~ {e}")
    return lines


def _render_active_text(d: DraftSession, tz: str, fmt: str) -> str:
    start_local = utc_ts_to_local_str(d.start_ts, tz, fmt)
    lines = [
        "🟢 活動進行中",
        f"活動：{d.activity_label}",
        f"開始：{start_local}",
    ]

    if _is_work(d):
        if _has_open_break(d):
            b_start = utc_ts_to_local_str(d.breaks[-1].start_ts, tz, fmt)
            lines.append(f"☕ 休息中（開始：{b_start}）")
            lines.append("（休息中可開啟其它活動）")
        elif d.breaks:
            lines.append(f"☕ 已記錄休息段數：{len(d.breaks)}")

    lines.append("")
    lines.append("你可以隨時結束或編輯開始時間。")
    return "\n".join(lines)


def _render_review_text(d: DraftSession, tz: str, fmt: str) -> str:
    start_local = utc_ts_to_local_str(d.start_ts, tz, fmt)
    end_local = utc_ts_to_local_str(d.end_ts or d.start_ts, tz, fmt) if d.end_ts else "（未設定）"
    note = d.note or "（無）"

    lines = [
        "🧾 活動確認",
        f"活動：{d.activity_label}",
        f"開始：{start_local}",
        f"結束：{end_local}",
    ]

    if _is_work(d):
        lines.extend(_render_breaks_lines(d, tz, fmt))

    if _is_strength(d):
        muscles = "、".join(sorted(d.selected_muscles)) if d.selected_muscles else "（未選）"
        lines.append(f"肌群：{muscles}")

    lines.extend([
        f"備註：{note}",
        "",
        "請確認內容，按 ✅確認存檔 才會寫入資料庫。",
    ])
    return "\n".join(lines)


def _render_breaks_manage_text(d: DraftSession, tz: str, fmt: str) -> str:
    lines = ["☕ 休息段管理"]
    lines.extend(_render_breaks_lines(d, tz, fmt))
    lines.append("")
    lines.append("選擇要編輯的休息段，或新增一段。")
    return "\n".join(lines)


def _render_break_editor_text(d: DraftSession, idx: int, tz: str, fmt: str) -> str:
    if idx < 0 or idx >= len(d.breaks):
        return "☕ 休息段編輯\n\n（找不到該休息段）"
    b = d.breaks[idx]
    s = utc_ts_to_local_str(b.start_ts, tz, fmt)
    e = utc_ts_to_local_str(b.end_ts, tz, fmt) if b.end_ts else "（未結束）"
    return (
        f"☕ 休息段編輯（第 {idx+1} 段）\n"
        f"開始：{s}\n"
        f"結束：{e}\n\n"
        "你可以修改開始/結束時間，或刪除此段。"
    )


def _current_view_draft(context: ContextTypes.DEFAULT_TYPE) -> DraftSession | None:
    # child view > work view > normal draft
    if context.user_data.get(UD_CHILD_DRAFT):
        return context.user_data.get(UD_CHILD_DRAFT)
    if context.user_data.get(UD_WORK_DRAFT):
        return context.user_data.get(UD_WORK_DRAFT)
    return context.user_data.get(UD_DRAFT)


def _quote_category(activity_type_id: str) -> str | None:
    # categories: work / workout / fun / growth / proactive_care
    if activity_type_id == "work":
        return "work"
    if activity_type_id in {"workout", "strength", "cardio"}:
        return "workout"
    if activity_type_id in {"fun", "social", "pc_games"}:
        return "fun"
    if activity_type_id in {"growth", "piano", "drawing", "cooking", "writing", "personal_dev", "job_search"}:
        return "growth"
    return None


async def _send_quote_if_any(update: Update, context: ContextTypes.DEFAULT_TYPE, activity_type_id: str) -> None:
    """
    Send quote as a separate message with an '了解！' button.
    Uses: bot_data["root"] + pick_quote()
    """
    root: Path | None = context.bot_data.get("root")
    settings: dict = context.bot_data.get("settings") or {}
    if not root:
        return

    cat = _quote_category(activity_type_id)
    if not cat:
        return

    qp = pick_quote(root, settings, cat)
    if not qp:
        return

    chat = update.effective_chat
    if not chat:
        return

    try:
        await context.bot.send_message(
            chat_id=chat.id,
            text=f"💬 {qp.text}",
            reply_markup=build_quote_ack_kb(),
        )
    except Exception:
        # quote failure must not block tracking
        return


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

    user_id = query.from_user.id

    # Start work as a persistent draft
    if activity_type_id == "work":
        chain_id = uuid4().hex[:10]
        work = DraftSession(
            telegram_user_id=user_id,
            activity_type_id="work",
            activity_label=activity_label,
            start_ts=utc_ts_now(),
            work_chain_id=chain_id,
        )
        context.user_data[UD_WORK_DRAFT] = work
        context.user_data.pop(UD_CHILD_DRAFT, None)
        context.user_data.pop(UD_DRAFT, None)
        context.user_data.pop(UD_EDIT_ACTIVITY_MODE, None)
        context.user_data.pop(UD_SUB_ACTIVITY_MODE, None)
        context.user_data.pop(UD_BR_INDEX, None)
        context.user_data.pop(UD_BR_ADD_TEMP_START, None)

        # ✅ quote (separate message)
        await _send_quote_if_any(update, context, activity_type_id="work")

        tz, fmt = _time_cfg(context)
        await query.edit_message_text(
            text=_render_active_text(work, tz, fmt),
            reply_markup=build_tracking_active_kb(is_work=True, can_open_other=_has_open_break(work)),
        )
        return

    # Normal (non-work) activity draft
    d = DraftSession(
        telegram_user_id=user_id,
        activity_type_id=activity_type_id,
        activity_label=activity_label,
        start_ts=utc_ts_now(),
    )
    context.user_data[UD_DRAFT] = d
    context.user_data.pop(UD_EDIT_ACTIVITY_MODE, None)
    context.user_data.pop(UD_SUB_ACTIVITY_MODE, None)

    # ✅ quote (separate message)
    await _send_quote_if_any(update, context, activity_type_id=activity_type_id)

    tz, fmt = _time_cfg(context)
    await query.edit_message_text(
        text=_render_active_text(d, tz, fmt),
        reply_markup=build_tracking_active_kb(is_work=False),
    )


async def start_child_activity_from_leaf(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    activity_type_id: str,
    activity_label: str,
) -> None:
    query = update.callback_query
    if not query:
        return
    await query.answer()

    work: DraftSession | None = context.user_data.get(UD_WORK_DRAFT)
    if not work or not _has_open_break(work):
        await query.edit_message_text("目前沒有『休息中的上班活動』可以開啟其它活動。請先開始上班並按下休息。")
        return

    user_id = query.from_user.id
    child = DraftSession(
        telegram_user_id=user_id,
        activity_type_id=activity_type_id,
        activity_label=activity_label,
        start_ts=utc_ts_now(),
        work_chain_id=work.work_chain_id,
    )
    context.user_data[UD_CHILD_DRAFT] = child
    context.user_data.pop(UD_DRAFT, None)
    context.user_data.pop(UD_EDIT_ACTIVITY_MODE, None)
    context.user_data.pop(UD_SUB_ACTIVITY_MODE, None)
    context.user_data.pop(UD_BR_INDEX, None)
    context.user_data.pop(UD_BR_ADD_TEMP_START, None)

    # ✅ quote (separate message)
    await _send_quote_if_any(update, context, activity_type_id=activity_type_id)

    tz, fmt = _time_cfg(context)
    await query.edit_message_text(
        text=_render_active_text(child, tz, fmt),
        reply_markup=build_tracking_active_kb(is_work=False, show_back_to_work=True),
    )


def build_conversation_handler() -> ConversationHandler:
    return ConversationHandler(
        entry_points=[CallbackQueryHandler(on_tracking_callback, pattern=f"^{CB_TRK}:")],
        states={
            EDIT_START: [MessageHandler(filters.TEXT & ~filters.COMMAND, on_edit_start_input)],
            EDIT_END: [MessageHandler(filters.TEXT & ~filters.COMMAND, on_edit_end_input)],
            EDIT_NOTE: [MessageHandler(filters.TEXT & ~filters.COMMAND, on_edit_note_input)],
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

    d = _current_view_draft(context)
    if not d:
        await query.edit_message_text("目前沒有進行中的活動。請用 /menu 重新開始。")
        return ConversationHandler.END

    tz, fmt = _time_cfg(context)
    data = query.data or ""
    action = data.split(":", 1)[1] if data.startswith(f"{CB_TRK}:") else ""

    # --- view switching ---
    if action == "back_to_work":
        work: DraftSession | None = context.user_data.get(UD_WORK_DRAFT)
        if not work:
            await query.edit_message_text("目前沒有上班活動可返回。")
            return ConversationHandler.END
        context.user_data.pop(UD_CHILD_DRAFT, None)
        await query.edit_message_text(
            text=_render_active_text(work, tz, fmt),
            reply_markup=build_tracking_active_kb(is_work=True, can_open_other=_has_open_break(work)),
        )
        return ConversationHandler.END

    if action == "open_other":
        work: DraftSession | None = context.user_data.get(UD_WORK_DRAFT)
        if not work or not _has_open_break(work):
            await query.edit_message_text(
                text=_render_active_text(work or d, tz, fmt),
                reply_markup=build_tracking_active_kb(is_work=_is_work(work or d), can_open_other=False),
            )
            return ConversationHandler.END

        context.user_data[UD_SUB_ACTIVITY_MODE] = True
        context.user_data[UD_MENU_PARENT_ID] = None
        from .menu import cmd_menu
        await cmd_menu(update, context)
        return ConversationHandler.END

    # --- Work break buttons (only affect work draft) ---
    if action == "break_start":
        work: DraftSession | None = context.user_data.get(UD_WORK_DRAFT)
        if not work:
            return ConversationHandler.END
        if _has_open_break(work):
            await query.edit_message_text(_render_active_text(work, tz, fmt),
                                          reply_markup=build_tracking_active_kb(is_work=True, can_open_other=True))
            return ConversationHandler.END
        work.breaks.append(BreakDraft(start_ts=utc_ts_now()))
        context.user_data[UD_WORK_DRAFT] = work
        await query.edit_message_text(_render_active_text(work, tz, fmt),
                                      reply_markup=build_tracking_active_kb(is_work=True, can_open_other=True))
        return ConversationHandler.END

    if action == "break_end":
        work: DraftSession | None = context.user_data.get(UD_WORK_DRAFT)
        if not work:
            return ConversationHandler.END
        if not _has_open_break(work):
            await query.edit_message_text(_render_active_text(work, tz, fmt),
                                          reply_markup=build_tracking_active_kb(is_work=True, can_open_other=False))
            return ConversationHandler.END
        work.breaks[-1].end_ts = utc_ts_now()
        context.user_data[UD_WORK_DRAFT] = work
        await query.edit_message_text(_render_active_text(work, tz, fmt),
                                      reply_markup=build_tracking_active_kb(is_work=True, can_open_other=False))
        return ConversationHandler.END

    # --- Strength muscles (child/normal) ---
    if action.startswith("muscle:"):
        if not _is_strength(d):
            return ConversationHandler.END
        muscle = action.split(":", 1)[1]
        if muscle in d.selected_muscles:
            d.selected_muscles.remove(muscle)
        else:
            d.selected_muscles.add(muscle)

        if context.user_data.get(UD_CHILD_DRAFT):
            context.user_data[UD_CHILD_DRAFT] = d
        else:
            context.user_data[UD_DRAFT] = d

        muscles = context.bot_data["activities"].get("muscle_groups") or []
        await query.edit_message_text(
            "💪 請選擇本次重訓肌群（可複選）：",
            reply_markup=build_strength_muscle_kb(muscles, d.selected_muscles),
        )
        return ConversationHandler.END

    if action == "muscle_done":
        show_back = bool(context.user_data.get(UD_CHILD_DRAFT))
        await query.edit_message_text(_render_review_text(d, tz, fmt), reply_markup=_review_kb(d, show_back_to_work=show_back))
        return ConversationHandler.END

    if action == "edit_muscles":
        if not _is_strength(d):
            show_back = bool(context.user_data.get(UD_CHILD_DRAFT))
            await query.edit_message_text(_render_review_text(d, tz, fmt), reply_markup=_review_kb(d, show_back_to_work=show_back))
            return ConversationHandler.END
        muscles = context.bot_data["activities"].get("muscle_groups") or []
        await query.edit_message_text("💪 編輯肌群（可複選）：", reply_markup=build_strength_muscle_kb(muscles, d.selected_muscles))
        return ConversationHandler.END

    # --- Work breaks manage (review) ---
    if action == "breaks_manage":
        work: DraftSession | None = context.user_data.get(UD_WORK_DRAFT)
        if not work:
            await query.edit_message_text(_render_review_text(d, tz, fmt), reply_markup=_review_kb(d))
            return ConversationHandler.END
        await query.edit_message_text(_render_breaks_manage_text(work, tz, fmt), reply_markup=build_breaks_manage_kb(len(work.breaks)))
        return ConversationHandler.END

    if action == "br_back_review":
        work: DraftSession | None = context.user_data.get(UD_WORK_DRAFT)
        if not work:
            return ConversationHandler.END
        await query.edit_message_text(_render_review_text(work, tz, fmt), reply_markup=_review_kb(work))
        return ConversationHandler.END

    if action == "br_back_list":
        work: DraftSession | None = context.user_data.get(UD_WORK_DRAFT)
        if not work:
            return ConversationHandler.END
        await query.edit_message_text(_render_breaks_manage_text(work, tz, fmt), reply_markup=build_breaks_manage_kb(len(work.breaks)))
        return ConversationHandler.END

    if action.startswith("br_sel:"):
        work: DraftSession | None = context.user_data.get(UD_WORK_DRAFT)
        if not work:
            return ConversationHandler.END
        idx = int(action.split(":", 1)[1])
        context.user_data[UD_BR_INDEX] = idx
        await query.edit_message_text(_render_break_editor_text(work, idx, tz, fmt), reply_markup=build_break_editor_kb(idx))
        return ConversationHandler.END

    if action.startswith("br_del:"):
        work: DraftSession | None = context.user_data.get(UD_WORK_DRAFT)
        if not work:
            return ConversationHandler.END
        idx = int(action.split(":", 1)[1])
        if 0 <= idx < len(work.breaks):
            work.breaks.pop(idx)
            context.user_data[UD_WORK_DRAFT] = work
        context.user_data.pop(UD_BR_INDEX, None)
        await query.edit_message_text(_render_breaks_manage_text(work, tz, fmt), reply_markup=build_breaks_manage_kb(len(work.breaks)))
        return ConversationHandler.END

    if action.startswith("br_edit_start:"):
        idx = int(action.split(":", 1)[1])
        context.user_data[UD_BR_INDEX] = idx
        await query.edit_message_text("請輸入該休息段新的『開始時間』：\n格式支援：HH:MM / YYYY-MM-DD HH:MM / YYYY/MM/DD HH:MM")
        return BR_EDIT_START

    if action.startswith("br_edit_end:"):
        idx = int(action.split(":", 1)[1])
        context.user_data[UD_BR_INDEX] = idx
        await query.edit_message_text("請輸入該休息段新的『結束時間』：\n格式支援：HH:MM / YYYY-MM-DD HH:MM / YYYY/MM/DD HH:MM")
        return BR_EDIT_END

    if action == "br_add":
        context.user_data.pop(UD_BR_ADD_TEMP_START, None)
        await query.edit_message_text("➕ 新增休息段\n\n請輸入『休息開始時間』：\n格式支援：HH:MM / YYYY-MM-DD HH:MM / YYYY/MM/DD HH:MM")
        return BR_ADD_START

    # --- core ---
    if action == "end":
        d.end_ts = utc_ts_now()

        # if ending work: close open break automatically
        if _is_work(d):
            work = context.user_data.get(UD_WORK_DRAFT)
            if work and _has_open_break(work):
                work.breaks[-1].end_ts = d.end_ts
                context.user_data[UD_WORK_DRAFT] = work

            await query.edit_message_text(_render_review_text(d, tz, fmt), reply_markup=_review_kb(d))
            return ConversationHandler.END

        # strength: go to muscles selection first
        if _is_strength(d):
            muscles = context.bot_data["activities"].get("muscle_groups") or []
            await query.edit_message_text("💪 請選擇本次重訓肌群（可複選）：", reply_markup=build_strength_muscle_kb(muscles, d.selected_muscles))
            return ConversationHandler.END

        show_back = bool(context.user_data.get(UD_CHILD_DRAFT))
        await query.edit_message_text(_render_review_text(d, tz, fmt), reply_markup=_review_kb(d, show_back_to_work=show_back))
        return ConversationHandler.END

    if action == "edit_start":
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
        await query.edit_message_text("請輸入備註內容（可直接打一段文字）。\n\n輸入後會回到確認畫面。")
        return EDIT_NOTE

    if action == "edit_activity":
        # child/normal only; work activity doesn't change
        context.user_data[UD_EDIT_ACTIVITY_MODE] = True
        context.user_data[UD_MENU_PARENT_ID] = None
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

        # tags
        tags: list[TagDraft] = []
        if d.work_chain_id:
            tags.append(TagDraft(session_id=session_id, tag_key="work_chain_id", tag_value=d.work_chain_id))

        if _is_strength(d) and d.selected_muscles:
            for m in sorted(d.selected_muscles):
                tags.append(TagDraft(session_id=session_id, tag_key="muscle", tag_value=m))

        if tags:
            insert_tags(db_path, tags)

        # segments (work breaks)
        if _is_work(d) and d.breaks:
            segs: list[SegmentDraft] = []
            for b in d.breaks:
                if b.end_ts is None:
                    continue
                segs.append(SegmentDraft(session_id=session_id, segment_type="break", start_ts=b.start_ts, end_ts=b.end_ts))
            if segs:
                insert_segments(db_path, segs)

        # If confirming child: go back to work view
        if context.user_data.get(UD_CHILD_DRAFT):
            context.user_data.pop(UD_CHILD_DRAFT, None)
            work: DraftSession | None = context.user_data.get(UD_WORK_DRAFT)
            if work:
                await query.edit_message_text(
                    text=_render_active_text(work, tz, fmt),
                    reply_markup=build_tracking_active_kb(is_work=True, can_open_other=_has_open_break(work)),
                )
                return ConversationHandler.END

        # If confirming work: clear work draft; else clear normal draft
        if _is_work(d):
            context.user_data.pop(UD_WORK_DRAFT, None)
        else:
            context.user_data.pop(UD_DRAFT, None)

        context.user_data.pop(UD_EDIT_ACTIVITY_MODE, None)
        context.user_data.pop(UD_SUB_ACTIVITY_MODE, None)
        context.user_data.pop(UD_BR_INDEX, None)
        context.user_data.pop(UD_BR_ADD_TEMP_START, None)

        await query.edit_message_text(f"✅ 已存檔（session_id={session_id}）\n\n你可以用 /menu 開始下一個活動。")
        return ConversationHandler.END

    if action == "discard":
        # discard child -> return to work
        if context.user_data.get(UD_CHILD_DRAFT):
            context.user_data.pop(UD_CHILD_DRAFT, None)
            work: DraftSession | None = context.user_data.get(UD_WORK_DRAFT)
            if work:
                await query.edit_message_text(
                    text=_render_active_text(work, tz, fmt),
                    reply_markup=build_tracking_active_kb(is_work=True, can_open_other=_has_open_break(work)),
                )
                return ConversationHandler.END

        # discard work or normal
        if _is_work(d):
            context.user_data.pop(UD_WORK_DRAFT, None)
        else:
            context.user_data.pop(UD_DRAFT, None)

        context.user_data.pop(UD_EDIT_ACTIVITY_MODE, None)
        context.user_data.pop(UD_SUB_ACTIVITY_MODE, None)
        context.user_data.pop(UD_BR_INDEX, None)
        context.user_data.pop(UD_BR_ADD_TEMP_START, None)

        await query.edit_message_text("🗑 已丟棄（未存檔）。\n\n你可以用 /menu 重新開始。")
        return ConversationHandler.END

    # default
    show_back = bool(context.user_data.get(UD_CHILD_DRAFT))
    if d.end_ts:
        await query.edit_message_text(_render_review_text(d, tz, fmt), reply_markup=_review_kb(d, show_back_to_work=show_back))
    else:
        if _is_work(d):
            await query.edit_message_text(
                _render_active_text(d, tz, fmt),
                reply_markup=build_tracking_active_kb(is_work=True, can_open_other=_has_open_break(d)),
            )
        else:
            await query.edit_message_text(
                _render_active_text(d, tz, fmt),
                reply_markup=build_tracking_active_kb(is_work=False, show_back_to_work=show_back),
            )
    return ConversationHandler.END


async def on_edit_start_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    d = _current_view_draft(context)
    if not d or not update.message:
        return ConversationHandler.END

    tz, fmt = _time_cfg(context)
    try:
        d.start_ts = parse_user_datetime_to_utc_ts(update.message.text, tz)
    except Exception:
        await update.message.reply_text("❌ 時間格式不正確。請再輸入一次，例如：14:30 或 2026-02-16 14:30")
        return EDIT_START

    if _is_work(d):
        context.user_data[UD_WORK_DRAFT] = d
    elif context.user_data.get(UD_CHILD_DRAFT):
        context.user_data[UD_CHILD_DRAFT] = d
    else:
        context.user_data[UD_DRAFT] = d

    show_back = bool(context.user_data.get(UD_CHILD_DRAFT))
    await update.message.reply_text(
        _render_review_text(d, tz, fmt) if d.end_ts else _render_active_text(d, tz, fmt),
        reply_markup=_review_kb(d, show_back_to_work=show_back) if d.end_ts else build_tracking_active_kb(
            is_work=_is_work(d),
            can_open_other=_has_open_break(d) if _is_work(d) else False,
            show_back_to_work=show_back,
        ),
    )
    return ConversationHandler.END


async def on_edit_end_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    d = _current_view_draft(context)
    if not d or not update.message:
        return ConversationHandler.END

    tz, fmt = _time_cfg(context)
    try:
        d.end_ts = parse_user_datetime_to_utc_ts(update.message.text, tz)
    except Exception:
        await update.message.reply_text("❌ 時間格式不正確。請再輸入一次，例如：16:05 或 2026-02-16 16:05")
        return EDIT_END

    if _is_work(d):
        context.user_data[UD_WORK_DRAFT] = d
    elif context.user_data.get(UD_CHILD_DRAFT):
        context.user_data[UD_CHILD_DRAFT] = d
    else:
        context.user_data[UD_DRAFT] = d

    show_back = bool(context.user_data.get(UD_CHILD_DRAFT))
    await update.message.reply_text(_render_review_text(d, tz, fmt), reply_markup=_review_kb(d, show_back_to_work=show_back))
    return ConversationHandler.END


async def on_edit_note_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    d = _current_view_draft(context)
    if not d or not update.message:
        return ConversationHandler.END

    note = (update.message.text or "").strip()
    d.note = note if note else None

    if _is_work(d):
        context.user_data[UD_WORK_DRAFT] = d
    elif context.user_data.get(UD_CHILD_DRAFT):
        context.user_data[UD_CHILD_DRAFT] = d
    else:
        context.user_data[UD_DRAFT] = d

    tz, fmt = _time_cfg(context)
    show_back = bool(context.user_data.get(UD_CHILD_DRAFT))
    await update.message.reply_text(_render_review_text(d, tz, fmt), reply_markup=_review_kb(d, show_back_to_work=show_back))
    return ConversationHandler.END


async def on_break_edit_start_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    work: DraftSession | None = context.user_data.get(UD_WORK_DRAFT)
    if not work or not update.message:
        return ConversationHandler.END

    idx = context.user_data.get(UD_BR_INDEX)
    tz, fmt = _time_cfg(context)
    if not (isinstance(idx, int) and 0 <= idx < len(work.breaks)):
        await update.message.reply_text(_render_breaks_manage_text(work, tz, fmt), reply_markup=build_breaks_manage_kb(len(work.breaks)))
        return ConversationHandler.END

    try:
        work.breaks[idx].start_ts = parse_user_datetime_to_utc_ts(update.message.text, tz)
    except Exception:
        await update.message.reply_text("❌ 時間格式不正確。請再輸入一次，例如：15:10 或 2026-02-16 15:10")
        return BR_EDIT_START

    context.user_data[UD_WORK_DRAFT] = work
    await update.message.reply_text(_render_break_editor_text(work, idx, tz, fmt), reply_markup=build_break_editor_kb(idx))
    return ConversationHandler.END


async def on_break_edit_end_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    work: DraftSession | None = context.user_data.get(UD_WORK_DRAFT)
    if not work or not update.message:
        return ConversationHandler.END

    idx = context.user_data.get(UD_BR_INDEX)
    tz, fmt = _time_cfg(context)
    if not (isinstance(idx, int) and 0 <= idx < len(work.breaks)):
        await update.message.reply_text(_render_breaks_manage_text(work, tz, fmt), reply_markup=build_breaks_manage_kb(len(work.breaks)))
        return ConversationHandler.END

    try:
        work.breaks[idx].end_ts = parse_user_datetime_to_utc_ts(update.message.text, tz)
    except Exception:
        await update.message.reply_text("❌ 時間格式不正確。請再輸入一次，例如：15:25 或 2026-02-16 15:25")
        return BR_EDIT_END

    context.user_data[UD_WORK_DRAFT] = work
    await update.message.reply_text(_render_break_editor_text(work, idx, tz, fmt), reply_markup=build_break_editor_kb(idx))
    return ConversationHandler.END


async def on_break_add_start_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    work: DraftSession | None = context.user_data.get(UD_WORK_DRAFT)
    if not work or not update.message:
        return ConversationHandler.END

    tz, _ = _time_cfg(context)
    try:
        start_ts = parse_user_datetime_to_utc_ts(update.message.text, tz)
    except Exception:
        await update.message.reply_text("❌ 時間格式不正確。請再輸入一次，例如：15:10 或 2026-02-16 15:10")
        return BR_ADD_START

    context.user_data[UD_BR_ADD_TEMP_START] = start_ts
    await update.message.reply_text("➕ 新增休息段\n\n請輸入『休息結束時間』：\n格式支援：HH:MM / YYYY-MM-DD HH:MM / YYYY/MM/DD HH:MM")
    return BR_ADD_END


async def on_break_add_end_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    work: DraftSession | None = context.user_data.get(UD_WORK_DRAFT)
    if not work or not update.message:
        return ConversationHandler.END

    tz, fmt = _time_cfg(context)
    start_ts = context.user_data.get(UD_BR_ADD_TEMP_START)
    if not isinstance(start_ts, int):
        await update.message.reply_text("❌ 新增流程遺失開始時間，請重新『新增休息段』。")
        return ConversationHandler.END

    try:
        end_ts = parse_user_datetime_to_utc_ts(update.message.text, tz)
    except Exception:
        await update.message.reply_text("❌ 時間格式不正確。請再輸入一次，例如：15:25 或 2026-02-16 15:25")
        return BR_ADD_END

    work.breaks.append(BreakDraft(start_ts=start_ts, end_ts=end_ts))
    context.user_data[UD_WORK_DRAFT] = work
    context.user_data.pop(UD_BR_ADD_TEMP_START, None)

    await update.message.reply_text(_render_breaks_manage_text(work, tz, fmt), reply_markup=build_breaks_manage_kb(len(work.breaks)))
    return ConversationHandler.END