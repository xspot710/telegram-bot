from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from telegram import Update
from telegram.ext import ContextTypes

from ..services.history_presenter import parse_custom_range_input
from ..services.firestore_sync_service import sync_sqlite_to_firestore
from ..store.repos.segment_repo import list_segments_for_session
from ..store.repos.session_attribute_repo import list_session_attributes
from ..store.repos.session_repo import delete_session_for_user, get_session_detail, list_sessions_in_range
from ..store.repos.tag_repo import list_tags_for_session
from ..ui.chat_cleanup import safe_delete_user_message, safe_edit_ui_message, set_ui_message
from ..ui.keyboards import CB_RECORDS, build_records_result_kb, build_records_root_kb, get_label_for_id


UD_RECORDS_STATE = "_records_state"
UD_RECORDS_UI = "records_ui_message"


def _label_of(context: ContextTypes.DEFAULT_TYPE, activity_type_id: str) -> str:
    tree = context.bot_data["activities"]["menu"]
    return get_label_for_id(tree, activity_type_id)


def _utc_range_for_local_day(day_str: str, tz: str) -> tuple[int, int]:
    local_tz = ZoneInfo(tz)
    y, m, d = map(int, day_str.split("-"))
    start_local = datetime(y, m, d, 0, 0, tzinfo=local_tz)
    end_local = start_local + timedelta(days=1)
    return (
        int(start_local.astimezone(timezone.utc).timestamp()),
        int(end_local.astimezone(timezone.utc).timestamp()),
    )


def _utc_range_for_local_days_inclusive(start_day: str, end_day: str, tz: str) -> tuple[int, int]:
    start_utc, _ = _utc_range_for_local_day(start_day, tz)
    _, end_utc = _utc_range_for_local_day(end_day, tz)
    return start_utc, end_utc


def _format_ts(ts: int | None, tz: str, fmt: str) -> str:
    if ts is None:
        return "（未結束）"
    return datetime.fromtimestamp(ts, tz=timezone.utc).astimezone(ZoneInfo(tz)).strftime(fmt)


def _render_root_text() -> str:
    return (
        "🗂 資料管理\n\n"
        "你可以先列出某個時間區間內的所有活動與 session_id，"
        "再用 session_id 查看詳細內容、刪除該筆活動，或同步到 Firestore。"
    )


def _render_list_text(context: ContextTypes.DEFAULT_TYPE, title: str, rows: list, tz: str, fmt: str) -> str:
    lines = [title, ""]
    if not rows:
        lines.append("（沒有資料）")
    else:
        for row in rows:
            label = _label_of(context, row.activity_type_id)
            end_local = _format_ts(row.end_ts, tz, fmt)
            start_local = _format_ts(row.start_ts, tz, fmt)
            parent = f" / parent={row.parent_session_id}" if row.parent_session_id is not None else ""
            lines.append(
                f"- session_id={row.session_id} | {label} | {start_local} ~ {end_local} | {row.status}{parent}"
            )
    lines.extend(["", "你可以繼續查看 session_id 詳情，或刪除某一筆資料。"])
    return "\n".join(lines)


def _render_detail_text(context: ContextTypes.DEFAULT_TYPE, detail, segments, attrs, tags, tz: str, fmt: str) -> str:
    label = _label_of(context, detail.activity_type_id)
    lines = [
        f"🔎 session_id={detail.session_id}",
        f"活動：{label}",
        f"狀態：{detail.status}",
        f"開始：{_format_ts(detail.start_ts, tz, fmt)}",
        f"結束：{_format_ts(detail.end_ts, tz, fmt)}",
        f"父活動 session_id：{detail.parent_session_id if detail.parent_session_id is not None else '（無）'}",
        f"備註：{detail.note or '（無）'}",
    ]

    if segments:
        lines.extend(["", "暫停/休息段："])
        for seg in segments:
            lines.append(
                f"- {seg.segment_type}: {_format_ts(seg.start_ts, tz, fmt)} ~ {_format_ts(seg.end_ts, tz, fmt)}"
            )

    if attrs:
        grouped = defaultdict(list)
        for attr in attrs:
            grouped[attr.attr_key].append(attr.attr_value)
        lines.extend(["", "屬性："])
        for key, values in sorted(grouped.items()):
            lines.append(f"- {key}: {'、'.join(values)}")

    legacy_tags = [tag for tag in tags if tag.tag_key != "work_chain_id"]
    if legacy_tags:
        grouped = defaultdict(list)
        for tag in legacy_tags:
            grouped[tag.tag_key].append(tag.tag_value)
        lines.extend(["", "舊標籤："])
        for key, values in sorted(grouped.items()):
            lines.append(f"- {key}: {'、'.join(values)}")

    return "\n".join(lines)


async def cmd_records(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message:
        sent = await update.message.reply_text(_render_root_text(), reply_markup=build_records_root_kb())
        set_ui_message(context, UD_RECORDS_UI, sent.chat_id, sent.message_id)
        await safe_delete_user_message(update, context)
    elif update.callback_query and update.callback_query.message:
        sent = await update.callback_query.message.reply_text(_render_root_text(), reply_markup=build_records_root_kb())
        set_ui_message(context, UD_RECORDS_UI, sent.chat_id, sent.message_id)


async def show_records_root(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query:
        return
    await query.answer()
    if query.message:
        set_ui_message(context, UD_RECORDS_UI, query.message.chat_id, query.message.message_id)
    context.user_data.pop(UD_RECORDS_STATE, None)
    await query.edit_message_text(_render_root_text(), reply_markup=build_records_root_kb())


async def on_records_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query:
        return
    await query.answer()
    if query.message:
        set_ui_message(context, UD_RECORDS_UI, query.message.chat_id, query.message.message_id)

    action = (query.data or "").split(":", 1)[1]
    tz = context.bot_data["settings"]["app"]["timezone"]
    fmt = context.bot_data["settings"]["ui"]["time_format"]
    db_path = context.bot_data["db_path"]
    root = context.bot_data.get("root")
    user_id = query.from_user.id

    if action == "back_root":
        context.user_data.pop(UD_RECORDS_STATE, None)
        await query.edit_message_text(_render_root_text(), reply_markup=build_records_root_kb())
        return

    if action == "today":
        day = datetime.now(ZoneInfo(tz)).date().isoformat()
        start_utc, end_utc = _utc_range_for_local_day(day, tz)
        rows = list_sessions_in_range(db_path, user_id, start_utc, end_utc)
        await query.edit_message_text(
            _render_list_text(context, f"📅 今日資料（{day}）", rows, tz, fmt),
            reply_markup=build_records_result_kb(),
        )
        return

    if action == "last7":
        end_day = datetime.now(ZoneInfo(tz)).date()
        start_day = end_day - timedelta(days=6)
        start_utc, end_utc = _utc_range_for_local_days_inclusive(start_day.isoformat(), end_day.isoformat(), tz)
        rows = list_sessions_in_range(db_path, user_id, start_utc, end_utc)
        await query.edit_message_text(
            _render_list_text(context, f"🗓 近 7 天資料（{start_day.isoformat()} ~ {end_day.isoformat()}）", rows, tz, fmt),
            reply_markup=build_records_result_kb(),
        )
        return

    if action == "custom_range":
        context.user_data[UD_RECORDS_STATE] = "await_custom_range"
        await query.edit_message_text(
            "🧾 請輸入查詢區間：\n"
            "格式：YYYY-MM-DD ~ YYYY-MM-DD\n"
            "例如：2026-03-01 ~ 2026-03-19",
            reply_markup=build_records_result_kb(),
        )
        return

    if action == "detail_prompt":
        context.user_data[UD_RECORDS_STATE] = "await_detail_id"
        await query.edit_message_text(
            "🔎 請輸入要查看的 session_id\n例如：123",
            reply_markup=build_records_result_kb(),
        )
        return

    if action == "delete_prompt":
        context.user_data[UD_RECORDS_STATE] = "await_delete_id"
        await query.edit_message_text(
            "🗑 請輸入要刪除的 session_id\n例如：123\n\n刪除後無法復原。",
            reply_markup=build_records_result_kb(),
        )
        return

    if action == "sync_firestore":
        try:
            result = sync_sqlite_to_firestore(db_path, root=root)
            text = (
                "☁️ Firestore 同步完成\n\n"
                f"新增：{result.inserted}\n"
                f"更新：{result.updated}\n"
                f"刪除：{result.deleted}\n"
                f"略過：{result.skipped}"
            )
        except Exception as exc:
            text = (
                "❌ Firestore 同步失敗\n\n"
                f"{type(exc).__name__}: {exc}\n\n"
                "請確認 .env 內的 FIREBASE_CREDENTIALS / FIREBASE_SERVICE_ACCOUNT_PATH 與 Firestore 權限設定。"
            )
        await query.edit_message_text(text, reply_markup=build_records_result_kb())
        return


async def on_records_text_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return

    state = context.user_data.get(UD_RECORDS_STATE)
    if state not in {"await_custom_range", "await_detail_id", "await_delete_id"}:
        return

    tz = context.bot_data["settings"]["app"]["timezone"]
    fmt = context.bot_data["settings"]["ui"]["time_format"]
    db_path = context.bot_data["db_path"]
    user_id = update.message.from_user.id
    text_in = (update.message.text or "").strip()

    if state == "await_custom_range":
        try:
            start_day, end_day = parse_custom_range_input(text_in)
        except Exception:
            await safe_delete_user_message(update, context)
            await update.message.reply_text("❌ 格式不正確。請輸入：YYYY-MM-DD ~ YYYY-MM-DD")
            return

        start_utc, end_utc = _utc_range_for_local_days_inclusive(start_day, end_day, tz)
        rows = list_sessions_in_range(db_path, user_id, start_utc, end_utc)
        out = _render_list_text(context, f"🧾 資料列表（{start_day} ~ {end_day}）", rows, tz, fmt)
        context.user_data.pop(UD_RECORDS_STATE, None)
        await safe_delete_user_message(update, context)
        if not await safe_edit_ui_message(context, UD_RECORDS_UI, text=out, reply_markup=build_records_result_kb()):
            sent = await update.message.reply_text(out, reply_markup=build_records_result_kb())
            set_ui_message(context, UD_RECORDS_UI, sent.chat_id, sent.message_id)
        return

    try:
        session_id = int(text_in)
    except Exception:
        await safe_delete_user_message(update, context)
        await update.message.reply_text("❌ 請輸入有效的 session_id 數字。")
        return

    if state == "await_detail_id":
        detail = get_session_detail(db_path, user_id, session_id)
        if not detail:
            await safe_delete_user_message(update, context)
            await update.message.reply_text("❌ 找不到這個 session_id，或它不屬於你。")
            return

        segments = list_segments_for_session(db_path, session_id)
        attrs = list_session_attributes(db_path, session_id)
        tags = list_tags_for_session(db_path, session_id)
        out = _render_detail_text(context, detail, segments, attrs, tags, tz, fmt)
        context.user_data.pop(UD_RECORDS_STATE, None)
        await safe_delete_user_message(update, context)
        if not await safe_edit_ui_message(context, UD_RECORDS_UI, text=out, reply_markup=build_records_result_kb()):
            sent = await update.message.reply_text(out, reply_markup=build_records_result_kb())
            set_ui_message(context, UD_RECORDS_UI, sent.chat_id, sent.message_id)
        return

    if state == "await_delete_id":
        deleted = delete_session_for_user(db_path, user_id, session_id)
        context.user_data.pop(UD_RECORDS_STATE, None)
        await safe_delete_user_message(update, context)
        msg = (
            f"✅ 已刪除 session_id={session_id}\n\n你可以繼續查詢其它資料。"
            if deleted
            else "❌ 找不到這個 session_id，或它不屬於你。"
        )
        if not await safe_edit_ui_message(context, UD_RECORDS_UI, text=msg, reply_markup=build_records_result_kb()):
            sent = await update.message.reply_text(msg, reply_markup=build_records_result_kb())
            set_ui_message(context, UD_RECORDS_UI, sent.chat_id, sent.message_id)
