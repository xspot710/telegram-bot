from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from telegram import InlineKeyboardButton, InlineKeyboardMarkup


# callback_data prefixes
CB_MENU = "menu"      # menu:open:<id> | menu:leaf:<id> | menu:back:<parent_id_or_root>
CB_TRK = "trk"        # tracking actions


def _has_children(item: Dict[str, Any]) -> bool:
    return bool(item.get("children"))


def build_menu_kb(menu_items: List[Dict[str, Any]], parent_id: str | None) -> InlineKeyboardMarkup:
    """
    Build menu keyboard for current level.
    - If item has children -> menu:open:<id>
    - If leaf -> menu:leaf:<id>
    - Add back button if not root.
    """
    rows: List[List[InlineKeyboardButton]] = []
    for item in menu_items:
        if _has_children(item):
            cb = f"{CB_MENU}:open:{item['id']}"
            label = f"📂 {item['label']}"
        else:
            cb = f"{CB_MENU}:leaf:{item['id']}"
            label = f"{item['label']}"
        rows.append([InlineKeyboardButton(label, callback_data=cb)])

    if parent_id is not None:
        rows.append([InlineKeyboardButton("⬅️ 返回", callback_data=f"{CB_MENU}:back:{parent_id}")])

    return InlineKeyboardMarkup(rows)


def build_tracking_active_kb() -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton("⏹ 結束", callback_data=f"{CB_TRK}:end")],
        [InlineKeyboardButton("🕒 編輯開始時間", callback_data=f"{CB_TRK}:edit_start")],
        [InlineKeyboardButton("🗑 取消（不存檔）", callback_data=f"{CB_TRK}:discard")],
    ]
    return InlineKeyboardMarkup(rows)


def build_tracking_review_kb() -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton("🕒 編輯開始時間", callback_data=f"{CB_TRK}:edit_start")],
        [InlineKeyboardButton("🕘 編輯結束時間", callback_data=f"{CB_TRK}:edit_end")],
        [InlineKeyboardButton("🧭 編輯活動項目", callback_data=f"{CB_TRK}:edit_activity")],
        [InlineKeyboardButton("📝 編輯備註", callback_data=f"{CB_TRK}:edit_note")],
        [InlineKeyboardButton("✅ 確認存檔", callback_data=f"{CB_TRK}:confirm")],
        [InlineKeyboardButton("🗑 丟棄（不存檔）", callback_data=f"{CB_TRK}:discard")],
    ]
    return InlineKeyboardMarkup(rows)


def find_item_and_parent_path(tree: List[Dict[str, Any]], item_id: str) -> Tuple[Optional[Dict[str, Any]], List[str]]:
    """
    Return (item, path_ids) where path_ids is the chain of ids to reach the item (excluding root).
    Example: workout -> strength => path ["workout", "strength"]
    """
    def dfs(nodes: List[Dict[str, Any]], path: List[str]) -> Tuple[Optional[Dict[str, Any]], List[str]]:
        for n in nodes:
            nid = n.get("id")
            if nid == item_id:
                return n, path + [nid]
            children = n.get("children") or []
            if children:
                found, found_path = dfs(children, path + [nid])
                if found:
                    return found, found_path
        return None, []

    return dfs(tree, [])


def get_children_by_parent_id(tree: List[Dict[str, Any]], parent_id: str | None) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """
    parent_id:
      - None means root menu
      - otherwise find that node and return its children
    Return (children, back_target_parent_id)
      - back_target_parent_id is the parent of current parent, or None if root.
      - for root current level, back_target_parent_id is None.
    """
    if parent_id is None:
        return tree, None

    # find node and its path
    node, path = find_item_and_parent_path(tree, parent_id)
    if not node:
        # fallback to root
        return tree, None

    children = node.get("children") or []
    # back target: previous element in path (parent of this node), or None => root
    if len(path) >= 2:
        back_target = path[-2]
    else:
        back_target = None
    return children, back_target


def get_label_for_id(tree: List[Dict[str, Any]], item_id: str) -> str:
    item, _ = find_item_and_parent_path(tree, item_id)
    return item.get("label") if item else item_id