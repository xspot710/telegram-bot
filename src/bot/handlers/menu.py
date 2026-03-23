from __future__ import annotations

from typing import Any, Dict, Optional

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from ..ui.chat_cleanup import safe_delete_user_message
from ..ui.keyboards import (
    build_menu_kb,
    get_children_by_parent_id,
    get_label_for_id,
    get_capabilities_for_id,
    CB_MENU,
)
from .tracking import (
    start_activity_from_leaf,
    UD_EDIT_ACTIVITY_MODE,
    UD_SUB_ACTIVITY_MODE,
)

from .daily_record import start_daily_boolean
from .history import show_history_root
from .records import show_records_root
from .sleep import start_sleep
from .wage import show_wage_root


WELCOME_TITLE = "📌 生活追蹤機器人"
WELCOME_HINT = "請選擇你現在要開始或切換到的項目："


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    context.user_data["menu_parent_id"] = None
    await _send_menu(update, context, parent_id=None)
    await safe_delete_user_message(update, context)


async def cmd_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    context.user_data["menu_parent_id"] = None
    await _send_menu(update, context, parent_id=None)
    await safe_delete_user_message(update, context)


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

        # ✅ 確認畫面編輯活動項目
        if context.user_data.get(UD_EDIT_ACTIVITY_MODE):
            await start_activity_from_leaf(update, context, activity_type_id=leaf_id, activity_label=label)
            return

        # ✅ routing
        if "history" in caps or leaf_id == "history":
            await show_history_root(update, context)
            return

        if "wage_calc" in caps or leaf_id == "wage":
            await show_wage_root(update, context)
            return

        if "record_admin" in caps or leaf_id == "records":
            await show_records_root(update, context)
            return

        if "sleep_track" in caps or leaf_id == "sleep":
            await start_sleep(update, context, activity_label=label)
            return

        if leaf_id == "retinol" or "daily_boolean" in caps:
            await start_daily_boolean(update, context, record_key=leaf_id, label=label)
            return

        await start_activity_from_leaf(update, context, activity_type_id=leaf_id, activity_label=label)
        return


async def _send_menu(update: Update, context: ContextTypes.DEFAULT_TYPE, parent_id: Optional[str]) -> None:
    activities: Dict[str, Any] = context.bot_data["activities"]
    tree = activities["menu"]

    children, back_target = get_children_by_parent_id(tree, parent_id)
    kb_parent = None if parent_id is None else ("root" if back_target is None else back_target)
    kb = build_menu_kb(children, parent_id=kb_parent)

    if context.user_data.get(UD_SUB_ACTIVITY_MODE):
        text = "🧩 子活動模式：請選擇要掛到目前活動底下的項目："
    elif context.user_data.get(UD_EDIT_ACTIVITY_MODE):
        text = "🧭 請選擇要改成哪一個活動項目："
    else:
        text = f"{WELCOME_TITLE}\n\n{WELCOME_HINT}"

    if update.message:
        await update.message.reply_text(text, reply_markup=kb)
    elif update.callback_query:
        await update.callback_query.edit_message_text(text, reply_markup=kb)
