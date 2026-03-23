from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from telegram import InlineKeyboardButton, InlineKeyboardMarkup


CB_MENU = "menu"
CB_TRK = "trk"
CB_DAILY = "daily"
CB_HIST = "hist"
CB_WAGE = "wage"
CB_QUOTE = "quote"
CB_RECORDS = "records"
CB_SLEEP = "sleep"


def _has_children(item: Dict[str, Any]) -> bool:
    return bool(item.get("children"))


def build_menu_kb(menu_items: List[Dict[str, Any]], parent_id: str | None) -> InlineKeyboardMarkup:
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


def find_item_and_parent_path(tree: List[Dict[str, Any]], item_id: str) -> Tuple[Optional[Dict[str, Any]], List[str]]:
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
    if parent_id is None:
        return tree, None

    node, path = find_item_and_parent_path(tree, parent_id)
    if not node:
        return tree, None

    children = node.get("children") or []
    back_target = path[-2] if len(path) >= 2 else None
    return children, back_target


def get_label_for_id(tree: List[Dict[str, Any]], item_id: str) -> str:
    item, _ = find_item_and_parent_path(tree, item_id)
    return item.get("label") if item else item_id


def get_capabilities_for_id(tree: List[Dict[str, Any]], item_id: str) -> List[str]:
    item, _ = find_item_and_parent_path(tree, item_id)
    return list(item.get("capabilities") or []) if item else []


def get_attributes_for_id(tree: List[Dict[str, Any]], item_id: str) -> List[Dict[str, Any]]:
    item, _ = find_item_and_parent_path(tree, item_id)
    return list(item.get("attributes") or []) if item else []


# -------- Quote UI --------

def build_quote_ack_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton("了解！", callback_data=f"{CB_QUOTE}:ack")]])


# -------- Tracking UI --------

def build_tracking_active_kb(
    is_work: bool,
    is_paused: bool = False,
    can_open_other: bool = False,
    show_back_to_work: bool = False,
) -> InlineKeyboardMarkup:
    rows: List[List[InlineKeyboardButton]] = []

    if show_back_to_work:
        rows.append([InlineKeyboardButton("⬅️ 回到上班", callback_data=f"{CB_TRK}:back_to_work")])

    if is_paused:
        rows.append([InlineKeyboardButton("▶️ 恢復活動", callback_data=f"{CB_TRK}:resume")])
    else:
        rows.append([
            InlineKeyboardButton("☕ 暫停" if is_work else "⏸ 暫停", callback_data=f"{CB_TRK}:pause"),
        ])

    rows.append([InlineKeyboardButton("🧩 新增子活動", callback_data=f"{CB_TRK}:open_other")])
    rows.append([InlineKeyboardButton("🔀 切換活動", callback_data=f"{CB_TRK}:switch")])

    rows.extend([
        [InlineKeyboardButton("⏹ 結束", callback_data=f"{CB_TRK}:end")],
        [InlineKeyboardButton("🕒 編輯開始時間", callback_data=f"{CB_TRK}:edit_start")],
        [InlineKeyboardButton("🗑 取消（不存檔）", callback_data=f"{CB_TRK}:discard")],
    ])
    return InlineKeyboardMarkup(rows)


def build_tracking_review_kb(
    is_work: bool,
    is_strength: bool,
    has_attributes: bool = False,
    show_back_to_work: bool = False,
) -> InlineKeyboardMarkup:
    rows: List[List[InlineKeyboardButton]] = []
    if show_back_to_work:
        rows.append([InlineKeyboardButton("⬅️ 回到上班", callback_data=f"{CB_TRK}:back_to_work")])

    rows.extend([
        [InlineKeyboardButton("🕒 編輯開始時間", callback_data=f"{CB_TRK}:edit_start")],
        [InlineKeyboardButton("🕘 編輯結束時間", callback_data=f"{CB_TRK}:edit_end")],
        [InlineKeyboardButton("🧭 編輯活動項目", callback_data=f"{CB_TRK}:edit_activity")],
        [InlineKeyboardButton("📝 編輯備註", callback_data=f"{CB_TRK}:edit_note")],
    ])
    rows.append([InlineKeyboardButton("⏸ 管理暫停段", callback_data=f"{CB_TRK}:breaks_manage")])
    if is_strength or has_attributes:
        rows.append([InlineKeyboardButton("🏷 編輯活動屬性", callback_data=f"{CB_TRK}:edit_attributes")])

    rows.extend([
        [InlineKeyboardButton("✅ 確認存檔", callback_data=f"{CB_TRK}:confirm")],
        [InlineKeyboardButton("🗑 丟棄（不存檔）", callback_data=f"{CB_TRK}:discard")],
    ])
    return InlineKeyboardMarkup(rows)


def build_strength_muscle_kb(muscles: List[str], selected: set[str]) -> InlineKeyboardMarkup:
    rows: List[List[InlineKeyboardButton]] = []
    for m in muscles:
        mark = "✅ " if m in selected else "⬜ "
        rows.append([InlineKeyboardButton(f"{mark}{m}", callback_data=f"{CB_TRK}:muscle:{m}")])

    rows.append([InlineKeyboardButton("完成選擇 ➜ 回到確認", callback_data=f"{CB_TRK}:muscle_done")])
    rows.append([InlineKeyboardButton("🗑 丟棄（不存檔）", callback_data=f"{CB_TRK}:discard")])
    return InlineKeyboardMarkup(rows)


def build_attribute_list_kb(attr_defs: List[Dict[str, Any]]) -> InlineKeyboardMarkup:
    rows: List[List[InlineKeyboardButton]] = []
    for attr in attr_defs:
        rows.append([InlineKeyboardButton(attr["label"], callback_data=f"{CB_TRK}:attr_pick:{attr['key']}")])
    rows.append([InlineKeyboardButton("⬅️ 回到確認", callback_data=f"{CB_TRK}:attr_back_review")])
    return InlineKeyboardMarkup(rows)


def build_attribute_multi_select_kb(attr_key: str, label: str, options: List[str], selected: set[str]) -> InlineKeyboardMarkup:
    rows: List[List[InlineKeyboardButton]] = []
    for option in options:
        mark = "✅ " if option in selected else "⬜ "
        rows.append([InlineKeyboardButton(f"{mark}{option}", callback_data=f"{CB_TRK}:attr_toggle:{attr_key}:{option}")])
    rows.append([InlineKeyboardButton(f"完成 {label}", callback_data=f"{CB_TRK}:attr_done:{attr_key}")])
    rows.append([InlineKeyboardButton("⬅️ 返回屬性列表", callback_data=f"{CB_TRK}:attr_back_list")])
    return InlineKeyboardMarkup(rows)


def build_breaks_manage_kb(segment_count: int, segment_label: str) -> InlineKeyboardMarkup:
    rows: List[List[InlineKeyboardButton]] = []
    for i in range(segment_count):
        rows.append([InlineKeyboardButton(f"編輯第 {i + 1} 段{segment_label}", callback_data=f"{CB_TRK}:br_sel:{i}")])
    rows.append([InlineKeyboardButton(f"➕ 新增{segment_label}段", callback_data=f"{CB_TRK}:br_add")])
    rows.append([InlineKeyboardButton("⬅️ 回到確認", callback_data=f"{CB_TRK}:br_back_review")])
    return InlineKeyboardMarkup(rows)


def build_break_editor_kb(index: int, segment_label: str) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(f"🕒 改{segment_label}開始", callback_data=f"{CB_TRK}:br_edit_start:{index}")],
        [InlineKeyboardButton(f"🕘 改{segment_label}結束", callback_data=f"{CB_TRK}:br_edit_end:{index}")],
        [InlineKeyboardButton(f"🗑 刪除此{segment_label}段", callback_data=f"{CB_TRK}:br_del:{index}")],
        [InlineKeyboardButton(f"⬅️ 回到{segment_label}段列表", callback_data=f"{CB_TRK}:br_back_list")],
    ]
    return InlineKeyboardMarkup(rows)


# -------- Daily record UI --------

def build_daily_record_kb(record_key: str, choice: Optional[str]) -> InlineKeyboardMarkup:
    yes_mark = "✅ 有做" if choice == "yes" else "有做"
    no_mark = "✅ 沒做" if choice == "no" else "沒做"

    rows = [
        [
            InlineKeyboardButton(yes_mark, callback_data=f"{CB_DAILY}:{record_key}:yes"),
            InlineKeyboardButton(no_mark, callback_data=f"{CB_DAILY}:{record_key}:no"),
        ],
        [InlineKeyboardButton("🕒 編輯記錄時間", callback_data=f"{CB_DAILY}:{record_key}:edit_time")],
        [InlineKeyboardButton("✅ 確認存檔", callback_data=f"{CB_DAILY}:{record_key}:confirm")],
        [InlineKeyboardButton("🗑 丟棄", callback_data=f"{CB_DAILY}:{record_key}:discard")],
        [InlineKeyboardButton("⬅️ 返回主選單", callback_data=f"{CB_MENU}:back:root")],
    ]
    return InlineKeyboardMarkup(rows)


# -------- Sleep UI --------

def build_sleep_active_kb() -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton("🛌 睡眠", callback_data=f"{CB_SLEEP}:sleep")],
        [InlineKeyboardButton("⏰ 起床", callback_data=f"{CB_SLEEP}:wake")],
        [InlineKeyboardButton("🗑 取消", callback_data=f"{CB_SLEEP}:discard")],
    ]
    return InlineKeyboardMarkup(rows)


def build_sleep_review_kb() -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton("🕒 編輯睡眠時間", callback_data=f"{CB_SLEEP}:edit_start")],
        [InlineKeyboardButton("🕘 編輯起床時間", callback_data=f"{CB_SLEEP}:edit_end")],
        [InlineKeyboardButton("📝 編輯備註", callback_data=f"{CB_SLEEP}:edit_note")],
        [InlineKeyboardButton("✅ 確認存檔", callback_data=f"{CB_SLEEP}:confirm")],
        [InlineKeyboardButton("🗑 捨棄不存", callback_data=f"{CB_SLEEP}:discard")],
    ]
    return InlineKeyboardMarkup(rows)


# -------- History UI --------

def build_history_root_kb() -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton("📅 今天", callback_data=f"{CB_HIST}:today")],
        [InlineKeyboardButton("🗓 近 7 天（逐日）", callback_data=f"{CB_HIST}:7d_daily")],
        [InlineKeyboardButton("📈 本週（週一～週日）統計 + 比例", callback_data=f"{CB_HIST}:this_week")],
        [InlineKeyboardButton("📉 上週（週一～週日）統計 + 比例", callback_data=f"{CB_HIST}:last_week")],
        [InlineKeyboardButton("📊 本月統計 + 比例", callback_data=f"{CB_HIST}:this_month")],
        [InlineKeyboardButton("📊 上月統計 + 比例", callback_data=f"{CB_HIST}:last_month")],
        [InlineKeyboardButton("🧾 自選時段", callback_data=f"{CB_HIST}:custom")],
        [InlineKeyboardButton("⬅️ 返回主選單", callback_data=f"{CB_MENU}:back:root")],
    ]
    return InlineKeyboardMarkup(rows)


def build_history_result_kb() -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton("⬅️ 返回查詢選單", callback_data=f"{CB_HIST}:back_root")],
        [InlineKeyboardButton("⬅️ 返回主選單", callback_data=f"{CB_MENU}:back:root")],
    ]
    return InlineKeyboardMarkup(rows)


def build_records_root_kb() -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton("📅 今天", callback_data=f"{CB_RECORDS}:today")],
        [InlineKeyboardButton("🗓 近 7 天", callback_data=f"{CB_RECORDS}:last7")],
        [InlineKeyboardButton("🧾 自選時段", callback_data=f"{CB_RECORDS}:custom_range")],
        [InlineKeyboardButton("🔎 查看 session 編號詳情", callback_data=f"{CB_RECORDS}:detail_prompt")],
        [InlineKeyboardButton("🗑 刪除 session 編號", callback_data=f"{CB_RECORDS}:delete_prompt")],
        [InlineKeyboardButton("☁️ 同步到 Firestore", callback_data=f"{CB_RECORDS}:sync_firestore")],
        [InlineKeyboardButton("⬅️ 返回主選單", callback_data=f"{CB_MENU}:back:root")],
    ]
    return InlineKeyboardMarkup(rows)


def build_records_result_kb() -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton("🔎 查看 session 編號詳情", callback_data=f"{CB_RECORDS}:detail_prompt")],
        [InlineKeyboardButton("🗑 刪除 session 編號", callback_data=f"{CB_RECORDS}:delete_prompt")],
        [InlineKeyboardButton("☁️ 同步到 Firestore", callback_data=f"{CB_RECORDS}:sync_firestore")],
        [InlineKeyboardButton("⬅️ 返回資料管理", callback_data=f"{CB_RECORDS}:back_root")],
        [InlineKeyboardButton("⬅️ 返回主選單", callback_data=f"{CB_MENU}:back:root")],
    ]
    return InlineKeyboardMarkup(rows)


def build_records_detail_kb(has_attributes: bool = False) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton("🧭 編輯活動", callback_data=f"{CB_RECORDS}:edit_activity")],
        [InlineKeyboardButton("🔗 編輯父活動", callback_data=f"{CB_RECORDS}:edit_parent")],
        [InlineKeyboardButton("🕒 編輯開始時間", callback_data=f"{CB_RECORDS}:edit_start")],
        [InlineKeyboardButton("🕘 編輯結束時間", callback_data=f"{CB_RECORDS}:edit_end")],
        [InlineKeyboardButton("📝 編輯備註", callback_data=f"{CB_RECORDS}:edit_note")],
        [InlineKeyboardButton("⏸ 編輯暫停/休息段", callback_data=f"{CB_RECORDS}:edit_segments")],
        [InlineKeyboardButton("🏷 編輯舊標籤", callback_data=f"{CB_RECORDS}:edit_tags")],
    ]
    if has_attributes:
        rows.append([InlineKeyboardButton("🏷 編輯屬性", callback_data=f"{CB_RECORDS}:edit_attributes")])
    rows.extend([
        [InlineKeyboardButton("🔎 查看其他 session", callback_data=f"{CB_RECORDS}:detail_prompt")],
        [InlineKeyboardButton("⬅️ 返回資料管理", callback_data=f"{CB_RECORDS}:back_root")],
        [InlineKeyboardButton("⬅️ 返回主選單", callback_data=f"{CB_MENU}:back:root")],
    ])
    return InlineKeyboardMarkup(rows)


# -------- Wage UI --------

def build_wage_root_kb() -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton("1️⃣ 最近的完整一週", callback_data=f"{CB_WAGE}:recent_week")],
        [InlineKeyboardButton("2️⃣ 使用者自選週期", callback_data=f"{CB_WAGE}:pick_week")],
        [InlineKeyboardButton("⬅️ 返回主選單", callback_data=f"{CB_MENU}:back:root")],
    ]
    return InlineKeyboardMarkup(rows)


def build_wage_result_kb() -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton("🧾 輸入『已匯入』時數", callback_data=f"{CB_WAGE}:import")],
        [InlineKeyboardButton("⬅️ 返回薪資選單", callback_data=f"{CB_WAGE}:back_root")],
        [InlineKeyboardButton("⬅️ 返回主選單", callback_data=f"{CB_MENU}:back:root")],
    ]
    return InlineKeyboardMarkup(rows)


def build_wage_import_kb() -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton("⬅️ 返回結果頁", callback_data=f"{CB_WAGE}:back_result")],
        [InlineKeyboardButton("⬅️ 返回主選單", callback_data=f"{CB_MENU}:back:root")],
    ]
    return InlineKeyboardMarkup(rows)
