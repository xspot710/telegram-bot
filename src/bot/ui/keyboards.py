from __future__ import annotations

from typing import Any, Dict, List, Optional

from telegram import InlineKeyboardButton, InlineKeyboardMarkup


# callback_data prefixes
CB_MENU = "menu"  # e.g. menu:work


def build_main_menu_kb(menu_items: List[Dict[str, Any]]) -> InlineKeyboardMarkup:
    rows: List[List[InlineKeyboardButton]] = []
    for item in menu_items:
        rows.append([InlineKeyboardButton(item["label"], callback_data=f"{CB_MENU}:{item['id']}")])
    return InlineKeyboardMarkup(rows)


def find_menu_item(menu_items: List[Dict[str, Any]], item_id: str) -> Optional[Dict[str, Any]]:
    for item in menu_items:
        if item.get("id") == item_id:
            return item
    return None