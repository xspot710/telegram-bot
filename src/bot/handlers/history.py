from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from telegram import Update
from telegram.ext import ContextTypes

from ..services.summary_service import (
    day_summary,
    last_n_days_summary,
    range_summary,
    muscles_in_day,
    daily_records_for_day,
)
from ..services.history_presenter import (
    render_range_summary,
    render_daily_breakdown_7d,
    iso_week_range_containing,
    month_range_containing,
    parse_custom_range_input,
)
from ..ui.keyboards import (
    CB_HIST,
    build_history_root_kb,
    build_history_result_kb,
    get_label_for_id,
)
from ..ui.chat_cleanup import safe_delete_user_message, safe_edit_ui_message, set_ui_message


UD_HIST_STATE = "_hist_state"  # e.g. "await_custom_range"
UD_HIST_UI = "history_ui_message"


async def cmd_history(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    Always available: open history UI in a NEW message,
    so it won't overwrite the current tracking message.
    """
    if update.message:
        sent = await update.message.reply_text("📚 歷史查詢\n\n請選擇：", reply_markup=build_history_root_kb())
        set_ui_message(context, UD_HIST_UI, sent.chat_id, sent.message_id)
        await safe_delete_user_message(update, context)
    elif update.callback_query and update.callback_query.message:
        sent = await update.callback_query.message.reply_text("📚 歷史查詢\n\n請選擇：", reply_markup=build_history_root_kb())
        set_ui_message(context, UD_HIST_UI, sent.chat_id, sent.message_id)


async def show_history_root(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query:
        return
    await query.answer()
    if query.message:
        set_ui_message(context, UD_HIST_UI, query.message.chat_id, query.message.message_id)
    context.user_data.pop(UD_HIST_STATE, None)
    await query.edit_message_text("📚 歷史查詢\n\n請選擇：", reply_markup=build_history_root_kb())


def _label_of(context: ContextTypes.DEFAULT_TYPE):
    tree = context.bot_data["activities"]["menu"]
    return lambda activity_type_id: get_label_for_id(tree, activity_type_id)


def _daily_record_line_of(entry, tz: str) -> str:
    local_dt = datetime.fromtimestamp(entry.record_ts, tz=ZoneInfo("UTC")).astimezone(ZoneInfo(tz))
    label = "A醇" if entry.record_key == "retinol" else entry.record_key
    value = "有做" if entry.record_value == "1" else "沒做"
    return f"{local_dt.strftime('%H:%M')} {label}：{value}"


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
        context.user_data.pop(UD_HIST_STATE, None)
        await query.edit_message_text("📚 歷史查詢\n\n請選擇：", reply_markup=build_history_root_kb())
        return

    settings = context.bot_data["settings"]
    tz = settings["app"]["timezone"]
    db_path = context.bot_data["db_path"]
    user_id = query.from_user.id

    label_of = _label_of(context)

    if action == "today":
        day_str = datetime.now(ZoneInfo(tz)).date().isoformat()
        rows = day_summary(db_path, user_id, day_str, tz)
        records = daily_records_for_day(db_path, user_id, day_str, tz)
        muscles = muscles_in_day(db_path, user_id, day_str, tz)
        if not rows and not records:
            await query.edit_message_text(f"📅 {day_str}\n\n（沒有資料）", reply_markup=build_history_result_kb())
            return

        lines = [f"📅 {day_str}"]
        if rows:
            total = sum(r.seconds for r in rows)
            lines.append(f"總計：{int(total//3600)}h {int((total%3600)//60)}m")
            lines.append("")
            for r in rows:
                label = label_of(r.activity_type_id)
                lines.append(f"- {label}: {int(r.seconds//3600)}h {int((r.seconds%3600)//60)}m")

        if muscles:
            lines.append("")
            lines.append(f"💪 重訓肌群：{'、'.join(muscles)}")

        if records:
            lines.append("")
            lines.append("🧾 日常記錄：")
            for entry in records:
                lines.append(f"- {_daily_record_line_of(entry, tz)}")

        await query.edit_message_text("\n".join(lines), reply_markup=build_history_result_kb())
        return

    if action == "7d_daily":
        rows = last_n_days_summary(db_path, user_id, 7, tz)
        by_day: dict[str, list] = defaultdict(list)
        for r in rows:
            by_day[r.date].append(r)

        muscles_by_day: dict[str, list[str]] = {}
        daily_records_by_day: dict[str, list] = {}

        local_today = datetime.now(ZoneInfo(tz)).date()
        has_any = False
        for i in range(7):
            day = (local_today - timedelta(days=i)).isoformat()
            day_records = daily_records_for_day(db_path, user_id, day, tz)
            if day in by_day or day_records:
                has_any = True
                muscles_by_day[day] = muscles_in_day(db_path, user_id, day, tz)
                daily_records_by_day[day] = day_records
                by_day.setdefault(day, [])

        if not has_any:
            await query.edit_message_text("🗓 近 7 天（逐日）\n\n（沒有資料）", reply_markup=build_history_result_kb())
            return

        text = render_daily_breakdown_7d(
            "🗓 近 7 天（逐日）",
            by_day=by_day,
            label_of=label_of,
            muscles_by_day=muscles_by_day,
            daily_records_by_day=daily_records_by_day,
            daily_record_line_of=lambda entry: _daily_record_line_of(entry, tz),
        )
        await query.edit_message_text(text, reply_markup=build_history_result_kb())
        return

    if action in ("this_week", "last_week", "this_month", "last_month"):
        today_str = datetime.now(ZoneInfo(tz)).date().isoformat()

        if action in ("this_week", "last_week"):
            start_day, end_day = iso_week_range_containing(today_str)
            if action == "last_week":
                # shift by -7 days
                s = datetime.fromisoformat(start_day).date() - timedelta(days=7)
                e = datetime.fromisoformat(end_day).date() - timedelta(days=7)
                start_day, end_day = s.isoformat(), e.isoformat()

            rows = range_summary(db_path, user_id, start_day, end_day, tz)
            title = f"📈 {'本週' if action=='this_week' else '上週'}（{start_day} ~ {end_day}）"
            text = render_range_summary(title, rows, label_of=label_of, include_ratio=True)
            await query.edit_message_text(text, reply_markup=build_history_result_kb())
            return

        if action in ("this_month", "last_month"):
            start_day, end_day = month_range_containing(today_str)
            if action == "last_month":
                # move to previous month by taking start_day - 1
                prev_anchor = (datetime.fromisoformat(start_day).date() - timedelta(days=1)).isoformat()
                start_day, end_day = month_range_containing(prev_anchor)

            rows = range_summary(db_path, user_id, start_day, end_day, tz)
            title = f"📊 {'本月' if action=='this_month' else '上月'}（{start_day} ~ {end_day}）"
            text = render_range_summary(title, rows, label_of=label_of, include_ratio=True)
            await query.edit_message_text(text, reply_markup=build_history_result_kb())
            return

    if action == "custom":
        context.user_data[UD_HIST_STATE] = "await_custom_range"
        await query.edit_message_text(
            "🧾 自選時段\n\n"
            "請輸入日期區間（同一行）：\n"
            "例如：2026-02-01 ~ 2026-02-15\n\n"
            "（輸入後我會計算統計 + 比例）",
            reply_markup=build_history_result_kb(),
        )
        return


async def on_history_text_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    Text router entry for custom range input.
    """
    if not update.message:
        return

    state = context.user_data.get(UD_HIST_STATE)
    if state != "await_custom_range":
        return

    settings = context.bot_data["settings"]
    tz = settings["app"]["timezone"]
    db_path = context.bot_data["db_path"]
    user_id = update.message.from_user.id

    label_of = _label_of(context)

    text_in = update.message.text or ""
    try:
        start_day, end_day = parse_custom_range_input(text_in)
    except Exception:
        await safe_delete_user_message(update, context)
        await update.message.reply_text(
            "❌ 格式不正確。\n請輸入：YYYY-MM-DD ~ YYYY-MM-DD\n例如：2026-02-01 ~ 2026-02-15"
        )
        return

    rows = range_summary(db_path, user_id, start_day, end_day, tz)
    title = f"🧾 自選時段（{start_day} ~ {end_day}）"
    out = render_range_summary(title, rows, label_of=label_of, include_ratio=True)

    context.user_data.pop(UD_HIST_STATE, None)
    await safe_delete_user_message(update, context)
    if not await safe_edit_ui_message(context, UD_HIST_UI, text=out, reply_markup=build_history_result_kb()):
        sent = await update.message.reply_text(out, reply_markup=build_history_result_kb())
        set_ui_message(context, UD_HIST_UI, sent.chat_id, sent.message_id)
