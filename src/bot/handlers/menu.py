from __future__ import annotations

from typing import Any, Dict

from telegram import Update
from telegram.ext import ContextTypes

from ..ui.keyboards import build_main_menu_kb, CB_MENU
from ..ui.messages import UIStrings


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _send_main_menu(update, context)


async def cmd_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _send_main_menu(update, context)


async def on_menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handles main menu taps (first layer only)."""
    query = update.callback_query
    if not query:
        return

    await query.answer()

    data = query.data or ""
    # Expected: "menu:<id>"
    if not data.startswith(f"{CB_MENU}:"):
        return

    item_id = data.split(":", 1)[1]
    activities: Dict[str, Any] = context.bot_data["activities"]
    menu_items = activities["menu"]

    # find label
    label = next((x["label"] for x in menu_items if x["id"] == item_id), item_id)

    # For now: just confirm selection (tracking flow comes next step)
    await query.edit_message_text(
        text=f"你選擇了：{label}\n\n（下一步會接上『開始記錄時間』流程）"
    )


async def _send_main_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    activities: Dict[str, Any] = context.bot_data["activities"]
    menu_items = activities["menu"]

    kb = build_main_menu_kb(menu_items)
    strings = UIStrings()

    if update.message:
        await update.message.reply_text(f"{strings.welcome_title}\n\n{strings.welcome_hint}", reply_markup=kb)
    elif update.callback_query:
        await update.callback_query.edit_message_text(
            f"{strings.welcome_title}\n\n{strings.welcome_hint}",
            reply_markup=kb
        )