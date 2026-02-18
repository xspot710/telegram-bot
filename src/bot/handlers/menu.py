from __future__ import annotations

from typing import Any, Dict, Optional

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from ..ui.keyboards import (
    build_menu_kb,
    get_children_by_parent_id,
    get_label_for_id,
    get_capabilities_for_id,
    CB_MENU,
    CB_TRK,
)
from .tracking import (
    start_activity_from_leaf,
    start_child_activity_from_leaf,
    UD_DRAFT,
    UD_EDIT_ACTIVITY_MODE,
    UD_SUB_ACTIVITY_MODE,
    DraftSession,
)
from ..ui.keyboards import build_tracking_review_kb
from ..services.time_service import utc_ts_to_local_str

from .daily_record import start_retinol
from .history import show_history_root
from .wage import show_wage_root


WELCOME_TITLE = "📌 生活追蹤機器人"
WELCOME_HINT = "請選擇你現在要開始記錄的項目："


def _time_cfg(context: ContextTypes.DEFAULT_TYPE) -> tuple[str, str]:
    settings = context.bot_data["settings"]
    tz = settings["app"]["timezone"]
    fmt = settings["ui"]["time_format"]
    return tz, fmt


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


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    context.user_data["menu_parent_id"] = None
    await _send_menu(update, context, parent_id=None)


async def cmd_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    context.user_data["menu_parent_id"] = None
    await _send_menu(update, context, parent_id=None)


async def on_menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query:
        return
    await query.answer()

    data = query.data or ""
    parts = data.split(":")
    if len(parts) < 3 or parts[0] != CB_MENU:
        return

    action = parts[1]
    value = parts[2]

    activities: Dict[str, Any] = context.bot_data["activities"]
    tree = activities["menu"]

    if action == "open":
        parent_id = value
        context.user_data["menu_parent_id"] = parent_id
        await _send_menu(update, context, parent_id=parent_id)
        return

    if action == "back":
        parent_id = None if value == "root" else value
        context.user_data["menu_parent_id"] = parent_id
        await _send_menu(update, context, parent_id=parent_id)
        return

    if action == "leaf":
        leaf_id = value
        label = get_label_for_id(tree, leaf_id)
        caps = get_capabilities_for_id(tree, leaf_id)

        # ✅ 子活動模式：從上班休息中進來
        if context.user_data.get(UD_SUB_ACTIVITY_MODE):
            context.user_data.pop(UD_SUB_ACTIVITY_MODE, None)
            await start_child_activity_from_leaf(update, context, activity_type_id=leaf_id, activity_label=label)
            return

        # ✅ 確認畫面編輯活動項目
        if context.user_data.get(UD_EDIT_ACTIVITY_MODE):
            d: DraftSession | None = context.user_data.get(UD_DRAFT)
            if not d:
                context.user_data.pop(UD_EDIT_ACTIVITY_MODE, None)
                await query.edit_message_text("目前沒有可編輯的活動。請用 /menu 重新開始。")
                return

            d.activity_type_id = leaf_id
            d.activity_label = label
            context.user_data[UD_DRAFT] = d
            context.user_data.pop(UD_EDIT_ACTIVITY_MODE, None)

            tz, fmt = _time_cfg(context)
            await query.edit_message_text(
                _render_review_text(d, tz, fmt),
                reply_markup=build_tracking_review_kb(is_work=False, is_strength=False),
            )
            return

        # ✅ routing
        if "history" in caps or leaf_id == "history":
            await show_history_root(update, context)
            return

        if "wage_calc" in caps or leaf_id == "wage":
            await show_wage_root(update, context)
            return

        if leaf_id == "retinol" or "daily_boolean" in caps:
            await start_retinol(update, context)
            return

        await start_activity_from_leaf(update, context, activity_type_id=leaf_id, activity_label=label)
        return


def _append_back_to_work_button(kb: InlineKeyboardMarkup) -> InlineKeyboardMarkup:
    rows = list(kb.inline_keyboard)
    rows.append([InlineKeyboardButton("⬅️ 回到上班畫面", callback_data=f"{CB_TRK}:back_to_work")])
    return InlineKeyboardMarkup(rows)


async def _send_menu(update: Update, context: ContextTypes.DEFAULT_TYPE, parent_id: Optional[str]) -> None:
    activities: Dict[str, Any] = context.bot_data["activities"]
    tree = activities["menu"]

    children, back_target = get_children_by_parent_id(tree, parent_id)
    kb_parent = None if parent_id is None else ("root" if back_target is None else back_target)
    kb = build_menu_kb(children, parent_id=kb_parent)

    if context.user_data.get(UD_SUB_ACTIVITY_MODE):
        text = "🧩 休息中：請選擇要開始的其它活動："
        kb = _append_back_to_work_button(kb)
    elif context.user_data.get(UD_EDIT_ACTIVITY_MODE):
        text = "🧭 請選擇要改成哪一個活動項目："
    else:
        text = f"{WELCOME_TITLE}\n\n{WELCOME_HINT}"

    if update.message:
        await update.message.reply_text(text, reply_markup=kb)
    elif update.callback_query:
        await update.callback_query.edit_message_text(text, reply_markup=kb)
