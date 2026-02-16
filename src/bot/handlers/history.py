from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from zoneinfo import ZoneInfo

from telegram import Update
from telegram.ext import ContextTypes

from ..services.summary_service import day_summary, last_n_days_summary
from ..ui.keyboards import (
    CB_HIST,
    build_history_root_kb,
    build_history_result_kb,
    get_label_for_id,
)


def _sec_to_hm(seconds: int) -> str:
    m = seconds // 60
    h = m // 60
    mm = m % 60
    return f"{h}h {mm}m" if h > 0 else f"{mm}m"


async def show_history_root(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query:
        return
    await query.answer()
    await query.edit_message_text("📚 歷史查詢\n\n請選擇：", reply_markup=build_history_root_kb())


async def on_history_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query:
        return
    await query.answer()

    data = query.data or ""
    if not data.startswith(f"{CB_HIST}:"):
        return

    action = data.split(":", 1)[1]

    if action == "back_root":
        await query.edit_message_text("📚 歷史查詢\n\n請選擇：", reply_markup=build_history_root_kb())
        return

    settings = context.bot_data["settings"]
    tz = settings["app"]["timezone"]
    db_path = context.bot_data["db_path"]
    tree = context.bot_data["activities"]["menu"]

    user_id = query.from_user.id

    if action == "today":
        day_str = datetime.now(ZoneInfo(tz)).date().isoformat()
        rows = day_summary(db_path, user_id, day_str, tz)

        if not rows:
            await query.edit_message_text(f"📅 {day_str}\n\n（沒有資料）", reply_markup=build_history_result_kb())
            return

        lines = [f"📅 {day_str} Summary"]
        for r in rows:
            label = get_label_for_id(tree, r.activity_type_id)
            lines.append(f"- {label}: {_sec_to_hm(r.seconds)}")
        await query.edit_message_text("\n".join(lines), reply_markup=build_history_result_kb())
        return

    if action == "7d":
        rows = last_n_days_summary(db_path, user_id, 7, tz)
        if not rows:
            await query.edit_message_text("🗓 近 7 天 Summary\n\n（沒有資料）", reply_markup=build_history_result_kb())
            return

        by_day = defaultdict(list)
        for r in rows:
            by_day[r.date].append(r)

        days_sorted = sorted(by_day.keys(), reverse=True)
        lines = ["🗓 近 7 天 Summary"]
        for d in days_sorted:
            lines.append(f"\n📅 {d}")
            for r in by_day[d]:
                label = get_label_for_id(tree, r.activity_type_id)
                lines.append(f"- {label}: {_sec_to_hm(r.seconds)}")

        await query.edit_message_text("\n".join(lines), reply_markup=build_history_result_kb())
        return