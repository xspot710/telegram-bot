from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from telegram import Update
from telegram.ext import (
    ContextTypes,
    ConversationHandler,
    CallbackQueryHandler,
    MessageHandler,
    filters,
)

from ..ui.chat_cleanup import safe_delete_user_message, safe_edit_ui_message, set_ui_message
from ..ui.keyboards import CB_WAGE, build_wage_root_kb, build_wage_result_kb, build_wage_import_kb
from ..wage.wage_service import (
    most_recent_complete_week,
    week_range_containing_date,
    compute_week_wage,
    ImportedHours,
    calc_imported_money,
)

W_PICK_DATE, W_IMPORT_INPUT = range(2)

UD_WAGE_WEEK = "wage_week"
UD_WAGE_LAST_RESULT = "wage_last_result"

# router uses this key to decide whether to route text to wage
UD_WAGE_STATE = "_wage_state"
UD_WAGE_UI = "wage_ui_message"


_DATE1 = re.compile(r"^\s*(\d{4})-(\d{2})-(\d{2})\s*$")
_DATE2 = re.compile(r"^\s*(\d{4})/(\d{2})/(\d{2})\s*$")


def _tz(context: ContextTypes.DEFAULT_TYPE) -> str:
    return context.bot_data["settings"]["app"]["timezone"]


def _render_result_text(bd, week) -> str:
    def money(x: float) -> str:
        return f"${x:,.2f}"

    lines = [
        "💰 薪資計算（估算）",
        f"週期：{week.week_start_local}（一）～ {week.week_end_local}（日）",
        "",
        f"平日工時：{bd.weekday_hours:.1f}h",
        f"平日夜間(22-23)工時：{bd.weekday_night_hours:.1f}h",
        f"週六工時：{bd.saturday_hours:.1f}h",
        f"週日工時：{bd.sunday_hours:.1f}h",
        "",
        f"時薪基礎：{bd.base_rate:.2f}",
        f"週總金額（gross）：{money(bd.gross_total)}",
        "",
        "（休息時間已扣除；工時以 0.5 小時為最小單位，並依規則四捨五入到半點/整點）",
    ]
    return "\n".join(lines)


def _parse_date_to_yyyy_mm_dd(text: str) -> str:
    s = (text or "").strip()
    m = _DATE1.match(s) or _DATE2.match(s)
    if not m:
        raise ValueError("bad date")
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    return f"{y:04d}-{mo:02d}-{d:02d}"


async def cmd_wage(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    ✅ Always available.
    Open wage menu in a NEW message, so it never overwrites tracking UI.
    """
    context.user_data.pop(UD_WAGE_STATE, None)

    if update.message:
        sent = await update.message.reply_text("💰 薪資計算\n\n請選擇：", reply_markup=build_wage_root_kb())
        set_ui_message(context, UD_WAGE_UI, sent.chat_id, sent.message_id)
        await safe_delete_user_message(update, context)
    elif update.callback_query and update.callback_query.message:
        sent = await update.callback_query.message.reply_text("💰 薪資計算\n\n請選擇：", reply_markup=build_wage_root_kb())
        set_ui_message(context, UD_WAGE_UI, sent.chat_id, sent.message_id)


# (Optional) conversation skeleton if you ever want to register it later; not required now.
def build_wage_conversation() -> ConversationHandler:
    return ConversationHandler(
        entry_points=[MessageHandler(filters.Regex(r"^$^"), _noop_entry)],  # never used
        states={
            W_PICK_DATE: [MessageHandler(filters.TEXT & ~filters.COMMAND, on_pick_date_input)],
            W_IMPORT_INPUT: [MessageHandler(filters.TEXT & ~filters.COMMAND, on_import_input)],
        },
        fallbacks=[],
        allow_reentry=True,
    )


async def _noop_entry(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    return ConversationHandler.END


async def show_wage_root(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    Used when Wage is opened from /menu (edits the menu message).
    """
    q = update.callback_query
    if not q:
        return
    await q.answer()
    if q.message:
        set_ui_message(context, UD_WAGE_UI, q.message.chat_id, q.message.message_id)
    context.user_data.pop(UD_WAGE_STATE, None)
    await q.edit_message_text("💰 薪資計算\n\n請選擇：", reply_markup=build_wage_root_kb())


async def on_wage_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q:
        return
    await q.answer()

    data = q.data or ""
    if not data.startswith(f"{CB_WAGE}:"):
        return

    action = data.split(":", 1)[1]
    tz = _tz(context)
    db_path = context.bot_data["db_path"]
    user_id = q.from_user.id

    if action == "back_root":
        context.user_data.pop(UD_WAGE_STATE, None)
        await q.edit_message_text("💰 薪資計算\n\n請選擇：", reply_markup=build_wage_root_kb())
        return

    if action == "recent_week":
        context.user_data.pop(UD_WAGE_STATE, None)
        week = most_recent_complete_week(tz)
        bd = compute_week_wage(db_path, user_id, week, tz)
        context.user_data[UD_WAGE_WEEK] = week
        context.user_data[UD_WAGE_LAST_RESULT] = bd
        await q.edit_message_text(_render_result_text(bd, week), reply_markup=build_wage_result_kb())
        return

    if action == "pick_week":
        # ✅ IMPORTANT: set state so router knows the next TEXT message is for wage date input
        context.user_data[UD_WAGE_STATE] = W_PICK_DATE
        await q.edit_message_text(
            "📅 請輸入任一日期（我會自動找出包含該日的完整一週：週一～週日）\n\n"
            "格式：YYYY-MM-DD 或 YYYY/MM/DD\n"
            "例如：2026-02-16"
        )
        return

    if action == "import":
        week = context.user_data.get(UD_WAGE_WEEK)
        bd = context.user_data.get(UD_WAGE_LAST_RESULT)
        if not week or not bd:
            context.user_data.pop(UD_WAGE_STATE, None)
            await q.edit_message_text("請先完成一次週薪資計算。", reply_markup=build_wage_root_kb())
            return

        context.user_data[UD_WAGE_STATE] = W_IMPORT_INPUT
        await q.edit_message_text(
            "🧾 輸入『已匯入』時數\n\n"
            "請貼上 4 行（單位：小時）：\n"
            "平日=<數字>\n"
            "平日夜間=<數字>\n"
            "週六=<數字>\n"
            "週日=<數字>\n\n"
            "例如：\n"
            "平日=20\n"
            "平日夜間=1.5\n"
            "週六=4\n"
            "週日=0\n\n"
            "我會算：\n"
            "1) 已匯入 gross 金額\n"
            "2) 週總 gross 金額\n"
            "3) 剩餘（可視為現金/未匯入）gross 金額",
            reply_markup=build_wage_import_kb(),
        )
        return

    if action == "back_result":
        context.user_data.pop(UD_WAGE_STATE, None)
        week = context.user_data.get(UD_WAGE_WEEK)
        bd = context.user_data.get(UD_WAGE_LAST_RESULT)
        if not week or not bd:
            await q.edit_message_text("💰 薪資計算\n\n請選擇：", reply_markup=build_wage_root_kb())
            return
        await q.edit_message_text(_render_result_text(bd, week), reply_markup=build_wage_result_kb())
        return


async def on_pick_date_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """
    Called by router when UD_WAGE_STATE == W_PICK_DATE
    """
    if not update.message:
        return ConversationHandler.END

    tz = _tz(context)
    db_path = context.bot_data["db_path"]
    user_id = update.message.from_user.id

    try:
        day = _parse_date_to_yyyy_mm_dd(update.message.text)
    except Exception:
        await update.message.reply_text("❌ 日期格式不正確，請用 YYYY-MM-DD 或 YYYY/MM/DD，例如：2026-02-16")
        return W_PICK_DATE

    # ✅ clear state after successful parse
    context.user_data.pop(UD_WAGE_STATE, None)

    week = week_range_containing_date(day, tz)
    bd = compute_week_wage(db_path, user_id, week, tz)
    context.user_data[UD_WAGE_WEEK] = week
    context.user_data[UD_WAGE_LAST_RESULT] = bd

    await safe_delete_user_message(update, context)
    text = _render_result_text(bd, week)
    markup = build_wage_result_kb()
    if not await safe_edit_ui_message(context, UD_WAGE_UI, text=text, reply_markup=markup):
        sent = await update.message.reply_text(text, reply_markup=markup)
        set_ui_message(context, UD_WAGE_UI, sent.chat_id, sent.message_id)
    return ConversationHandler.END


async def on_import_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """
    Called by router when UD_WAGE_STATE == W_IMPORT_INPUT
    """
    if not update.message:
        return ConversationHandler.END

    week = context.user_data.get(UD_WAGE_WEEK)
    bd = context.user_data.get(UD_WAGE_LAST_RESULT)
    if not week or not bd:
        context.user_data.pop(UD_WAGE_STATE, None)
        await update.message.reply_text("請先完成一次週薪資計算。", reply_markup=build_wage_root_kb())
        return ConversationHandler.END

    text = update.message.text or ""
    kv = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or "=" not in line:
            continue
        k, v = line.split("=", 1)
        kv[k.strip()] = v.strip()

    def f(key: str) -> float:
        return float(kv.get(key, "0") or "0")

    try:
        imported = ImportedHours(
            weekday=f("平日"),
            weekday_night=f("平日夜間"),
            saturday=f("週六"),
            sunday=f("週日"),
        )
    except Exception:
        await update.message.reply_text("❌ 解析失敗。請用：平日=.. 平日夜間=.. 週六=.. 週日=..（每行一個）")
        return W_IMPORT_INPUT

    # ✅ clear state after successful parse
    context.user_data.pop(UD_WAGE_STATE, None)

    im = calc_imported_money(imported)

    total = bd.gross_total
    remaining = total - im.gross

    def money(x: float) -> str:
        return f"${x:,.2f}"

    msg = (
        "🧾 已匯入 vs 週總（gross）\n"
        f"週期：{week.week_start_local}～{week.week_end_local}\n\n"
        f"✅ 週總 gross：{money(total)}\n"
        f"✅ 已匯入 gross：{money(im.gross)}\n"
        f"🧮 剩餘 gross（可視為現金/未匯入）：{money(remaining)}\n\n"
        "（此處只按你輸入的『已匯入時數』做估算。）"
    )

    await safe_delete_user_message(update, context)
    markup = build_wage_result_kb()
    if not await safe_edit_ui_message(context, UD_WAGE_UI, text=msg, reply_markup=markup):
        sent = await update.message.reply_text(msg, reply_markup=markup)
        set_ui_message(context, UD_WAGE_UI, sent.chat_id, sent.message_id)
    return ConversationHandler.END
