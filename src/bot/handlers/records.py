from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from telegram import Update
from telegram.ext import ContextTypes

from ..services.firestore_sync_service import sync_sqlite_to_firestore
from ..services.history_presenter import parse_custom_range_input
from ..services.time_service import parse_user_datetime_to_utc_ts
from ..store.repos.segment_repo import SegmentDraft, list_segments_for_session, replace_segments
from ..store.repos.session_attribute_repo import (
    SessionAttributeDraft,
    list_session_attributes,
    replace_session_attributes,
)
from ..store.repos.session_repo import (
    SessionDraft,
    delete_session_for_user_by_identifier,
    finalize_session,
    get_session_code,
    get_session_detail,
    list_sessions_in_range,
    resolve_session_detail_for_user,
)
from ..store.repos.tag_repo import TagDraft, list_tags_for_session, replace_tags
from ..ui.chat_cleanup import safe_delete_user_message, safe_edit_ui_message, set_ui_message
from ..ui.keyboards import (
    CB_RECORDS,
    build_records_detail_kb,
    build_records_result_kb,
    build_records_root_kb,
    get_attributes_for_id,
    get_capabilities_for_id,
    get_label_for_id,
)


UD_RECORDS_STATE = "_records_state"
UD_RECORDS_UI = "records_ui_message"
UD_RECORDS_DETAIL_SESSION_ID = "_records_detail_session_id"


def _label_of(context: ContextTypes.DEFAULT_TYPE, activity_type_id: str) -> str:
    tree = context.bot_data["activities"]["menu"]
    return get_label_for_id(tree, activity_type_id)


def _activity_attr_defs(context: ContextTypes.DEFAULT_TYPE, activity_type_id: str) -> list[dict]:
    tree = context.bot_data["activities"]["menu"]
    return get_attributes_for_id(tree, activity_type_id)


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


def _can_sync(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    # Sync covers the entire database, including deletions for other users.
    owner = context.bot_data.get("owner_user_id")
    user = update.effective_user
    chat = update.effective_chat
    return (
        type(owner) is int and owner > 0
        and user is not None and user.id == owner
        and chat is not None and chat.type == "private" and chat.id == owner
    )


def _render_root_text() -> str:
    return (
        "🗂 資料管理\n\n"
        "你可以先列出某個時間區間內的所有活動與 session 編號，"
        "再用 session 編號查看詳情、修改或刪除資料。"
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
                f"- session={row.session_code} | {label} | {start_local} ~ {end_local} | {row.status}{parent}"
            )
    lines.extend(["", "你可以繼續查看 session 編號詳情，或刪除某一筆資料。"])
    return "\n".join(lines)


def _render_detail_text(context: ContextTypes.DEFAULT_TYPE, detail, segments, attrs, tags, tz: str, fmt: str) -> str:
    label = _label_of(context, detail.activity_type_id)
    parent_code = get_session_code(context.bot_data["db_path"], detail.parent_session_id) if detail.parent_session_id is not None else None
    lines = [
        f"🔎 session={detail.session_code}",
        f"活動：{label}（{detail.activity_type_id}）",
        f"狀態：{detail.status}",
        f"開始：{_format_ts(detail.start_ts, tz, fmt)}",
        f"結束：{_format_ts(detail.end_ts, tz, fmt)}",
        f"父活動：{parent_code or '（無）'}",
        f"備註：{detail.note or '（無）'}",
    ]

    if segments:
        lines.extend(["", "暫停/休息段："])
        for seg in segments:
            lines.append(
                f"- {seg.segment_type}: {_format_ts(seg.start_ts, tz, fmt)} ~ {_format_ts(seg.end_ts, tz, fmt)}"
            )
    else:
        lines.extend(["", "暫停/休息段：", "- （無）"])

    if attrs:
        grouped = defaultdict(list)
        for attr in attrs:
            grouped[attr.attr_key].append(attr.attr_value)
        lines.extend(["", "屬性："])
        for key, values in sorted(grouped.items()):
            lines.append(f"- {key}: {'、'.join(values)}")
    elif _activity_attr_defs(context, detail.activity_type_id):
        lines.extend(["", "屬性：", "- （無）"])

    if tags:
        grouped = defaultdict(list)
        for tag in tags:
            grouped[tag.tag_key].append(tag.tag_value)
        lines.extend(["", "舊標籤："])
        for key, values in sorted(grouped.items()):
            lines.append(f"- {key}: {'、'.join(values)}")

    lines.extend(["", "這一頁可以直接編輯活動、父活動、時間、備註、屬性、暫停/休息段與舊標籤。"])
    return "\n".join(lines)


def _render_activity_prompt(context: ContextTypes.DEFAULT_TYPE) -> str:
    tree = context.bot_data["activities"]["menu"]
    lines = ["🧭 請輸入新的活動 id 或活動名稱，例如："]
    for item in _activity_choices(tree):
        lines.append(f"- {item['id']} / {item['label']}")
    return "\n".join(lines)


def _render_attributes_prompt(context: ContextTypes.DEFAULT_TYPE, detail) -> str:
    defs = _activity_attr_defs(context, detail.activity_type_id)
    if not defs:
        return "這個活動目前沒有可編輯的屬性。"

    lines = ["🏷 請輸入新的屬性內容，每行一個 key=value。", "要清空請輸入 clear。", "", "可用欄位："]
    for attr in defs:
        if attr.get("type") == "multi_select":
            options = "、".join(attr.get("options") or [])
            lines.append(f"- {attr['key']}={options}（多選請用逗號分隔）")
        else:
            lines.append(f"- {attr['key']}=內容")
    return "\n".join(lines)


def _render_segments_prompt(detail, tz: str, fmt: str) -> str:
    return (
        "⏸ 請輸入新的暫停/休息段，每行一段。\n"
        "格式支援：HH:MM ~ HH:MM 或 YYYY-MM-DD HH:MM ~ YYYY-MM-DD HH:MM\n"
        "要清空請輸入 clear。\n\n"
        f"活動開始：{_format_ts(detail.start_ts, tz, fmt)}\n"
        f"活動結束：{_format_ts(detail.end_ts, tz, fmt)}"
    )


def _render_tags_prompt() -> str:
    return "🏷 請輸入新的舊標籤內容，每行一個 key=value。\n要清空請輸入 clear。"


def _current_detail(context: ContextTypes.DEFAULT_TYPE, db_path, user_id: int):
    session_id = context.user_data.get(UD_RECORDS_DETAIL_SESSION_ID)
    if not session_id:
        return None
    return get_session_detail(db_path, user_id, int(session_id))


def _set_current_detail(context: ContextTypes.DEFAULT_TYPE, session_id: int | None) -> None:
    if session_id is None:
        context.user_data.pop(UD_RECORDS_DETAIL_SESSION_ID, None)
    else:
        context.user_data[UD_RECORDS_DETAIL_SESSION_ID] = session_id


def _segment_type_of(activity_type_id: str) -> str:
    return "break" if activity_type_id == "work" else "pause"


def _activity_choices(tree: list[dict]) -> list[dict]:
    out: list[dict] = []

    def walk(nodes: list[dict]) -> None:
        for node in nodes:
            children = list(node.get("children") or [])
            if children:
                walk(children)
                continue
            caps = set(get_capabilities_for_id(tree, node["id"]))
            if caps & {"daily_boolean", "history", "wage_calc", "record_admin"}:
                continue
            out.append({"id": node["id"], "label": node["label"]})

    walk(tree)
    return out


def _resolve_activity_input(context: ContextTypes.DEFAULT_TYPE, text: str) -> tuple[str, str] | None:
    choices = _activity_choices(context.bot_data["activities"]["menu"])
    by_id = {item["id"].lower(): item for item in choices}
    by_label = {item["label"].lower(): item for item in choices}
    key = text.strip().lower()
    item = by_id.get(key) or by_label.get(key)
    if not item:
        return None
    return str(item["id"]), str(item["label"])


def _prune_attr_rows(context: ContextTypes.DEFAULT_TYPE, activity_type_id: str, rows: list[SessionAttributeDraft]) -> list[SessionAttributeDraft]:
    valid = {attr["key"] for attr in _activity_attr_defs(context, activity_type_id)}
    return [row for row in rows if row.attr_key in valid]


def _parse_attributes_input(
    context: ContextTypes.DEFAULT_TYPE,
    detail,
    text: str,
) -> list[SessionAttributeDraft]:
    defs = {attr["key"]: attr for attr in _activity_attr_defs(context, detail.activity_type_id)}
    if not defs:
        return []

    raw = text.strip()
    if raw.lower() == "clear":
        return []

    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    if not lines:
        return []

    rows: list[SessionAttributeDraft] = []
    seen_keys: set[str] = set()
    for line in lines:
        if "=" not in line:
            raise ValueError("每一行都要是 key=value")
        key, value = [part.strip() for part in line.split("=", 1)]
        if key not in defs:
            raise ValueError(f"不支援的屬性：{key}")
        seen_keys.add(key)
        attr_def = defs[key]
        if attr_def.get("type") == "multi_select":
            options = {str(opt) for opt in attr_def.get("options") or []}
            items = [item.strip() for item in value.replace("，", ",").split(",") if item.strip()]
            invalid = [item for item in items if item not in options]
            if invalid:
                raise ValueError(f"{key} 含有無效選項：{'、'.join(invalid)}")
            for item in sorted(set(items)):
                rows.append(SessionAttributeDraft(session_id=detail.session_id, attr_key=key, attr_value=item))
        else:
            rows.append(SessionAttributeDraft(session_id=detail.session_id, attr_key=key, attr_value=value))

    return [row for row in rows if row.attr_key in seen_keys]


def _parse_segments_input(detail, text: str, tz: str) -> list[SegmentDraft]:
    raw = text.strip()
    if raw.lower() == "clear":
        return []

    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    if not lines:
        return []

    rows: list[SegmentDraft] = []
    seg_type = _segment_type_of(detail.activity_type_id)
    for line in lines:
        if "~" not in line:
            raise ValueError("每一行都要是 開始 ~ 結束")
        start_text, end_text = [part.strip() for part in line.split("~", 1)]
        start_ts = parse_user_datetime_to_utc_ts(start_text, tz)
        end_ts = parse_user_datetime_to_utc_ts(end_text, tz)
        rows.append(
            SegmentDraft(
                session_id=detail.session_id,
                segment_type=seg_type,
                start_ts=start_ts,
                end_ts=end_ts,
            )
        )
    _validate_segments(detail.start_ts, detail.end_ts, rows)
    return rows


def _parse_tags_input(detail, text: str) -> list[TagDraft]:
    raw = text.strip()
    if raw.lower() == "clear":
        return []
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    rows: list[TagDraft] = []
    for line in lines:
        if "=" not in line:
            raise ValueError("每一行都要是 key=value")
        key, value = [part.strip() for part in line.split("=", 1)]
        if not key or not value:
            raise ValueError("標籤的 key 和 value 都不能空白")
        rows.append(TagDraft(session_id=detail.session_id, tag_key=key, tag_value=value))
    return rows


def _validate_segments(start_ts: int, end_ts: int | None, segments: list[SegmentDraft]) -> None:
    intervals: list[tuple[int, int]] = []
    for seg in segments:
        if seg.end_ts is None:
            raise ValueError("暫停/休息段還沒結束。")
        if seg.end_ts <= seg.start_ts:
            raise ValueError("暫停/休息段的結束時間必須晚於開始時間。")
        if seg.start_ts < start_ts:
            raise ValueError("暫停/休息段不可早於活動開始時間。")
        if end_ts is not None and seg.end_ts > end_ts:
            raise ValueError("暫停/休息段不可晚於活動結束時間。")
        intervals.append((seg.start_ts, seg.end_ts))

    intervals.sort()
    for i in range(1, len(intervals)):
        if intervals[i][0] < intervals[i - 1][1]:
            raise ValueError("暫停/休息段不可重疊。")


def _persist_record_edit(
    context: ContextTypes.DEFAULT_TYPE,
    *,
    detail,
    activity_type_id: str,
    start_ts: int,
    end_ts: int | None,
    note: str | None,
    parent_session_id: int | None,
    attrs: list[SessionAttributeDraft],
    segments: list[SegmentDraft],
    tags: list[TagDraft],
) -> None:
    if end_ts is not None and end_ts < start_ts:
        raise ValueError("結束時間不能早於開始時間。")
    _validate_segments(start_ts, end_ts, segments)

    db_path = context.bot_data["db_path"]
    finalize_session(
        db_path,
        SessionDraft(
            session_id=detail.session_id,
            telegram_user_id=detail.telegram_user_id,
            activity_type_id=activity_type_id,
            start_ts=start_ts,
            end_ts=end_ts,
            note=note,
            parent_session_id=parent_session_id,
        ),
    )
    replace_segments(db_path, detail.session_id, segments)
    replace_session_attributes(db_path, detail.session_id, attrs)
    replace_tags(db_path, detail.session_id, tags)


async def _show_detail(context: ContextTypes.DEFAULT_TYPE, detail, *, query=None, message=None) -> None:
    tz = context.bot_data["settings"]["app"]["timezone"]
    fmt = context.bot_data["settings"]["ui"]["time_format"]
    db_path = context.bot_data["db_path"]
    segments = list_segments_for_session(db_path, detail.session_id)
    attrs = list_session_attributes(db_path, detail.session_id)
    tags = list_tags_for_session(db_path, detail.session_id)
    text = _render_detail_text(context, detail, segments, attrs, tags, tz, fmt)
    markup = build_records_detail_kb(has_attributes=bool(_activity_attr_defs(context, detail.activity_type_id)))
    _set_current_detail(context, detail.session_id)
    if query is not None:
        await query.edit_message_text(text, reply_markup=markup)
        return
    if not await safe_edit_ui_message(context, UD_RECORDS_UI, text=text, reply_markup=markup):
        sent = await message.reply_text(text, reply_markup=markup)
        set_ui_message(context, UD_RECORDS_UI, sent.chat_id, sent.message_id)


async def cmd_records(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    markup = build_records_root_kb(allow_sync=_can_sync(update, context))
    if update.message:
        sent = await update.message.reply_text(_render_root_text(), reply_markup=markup)
        set_ui_message(context, UD_RECORDS_UI, sent.chat_id, sent.message_id)
        await safe_delete_user_message(update, context)
    elif update.callback_query and update.callback_query.message:
        sent = await update.callback_query.message.reply_text(_render_root_text(), reply_markup=markup)
        set_ui_message(context, UD_RECORDS_UI, sent.chat_id, sent.message_id)


async def show_records_root(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query:
        return
    await query.answer()
    if query.message:
        set_ui_message(context, UD_RECORDS_UI, query.message.chat_id, query.message.message_id)
    context.user_data.pop(UD_RECORDS_STATE, None)
    _set_current_detail(context, None)
    markup = build_records_root_kb(allow_sync=_can_sync(update, context))
    await query.edit_message_text(_render_root_text(), reply_markup=markup)


async def on_records_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query:
        return
    action = (query.data or "").partition(":")[2]
    # Old inline buttons remain clickable after the configured owner changes.
    if action == "sync_firestore" and not _can_sync(update, context):
        await query.answer("無法執行同步。", show_alert=True)
        return
    await query.answer()
    if query.message:
        set_ui_message(context, UD_RECORDS_UI, query.message.chat_id, query.message.message_id)

    tz = context.bot_data["settings"]["app"]["timezone"]
    fmt = context.bot_data["settings"]["ui"]["time_format"]
    db_path = context.bot_data["db_path"]
    root = context.bot_data.get("root")
    user_id = query.from_user.id

    if action == "back_root":
        context.user_data.pop(UD_RECORDS_STATE, None)
        _set_current_detail(context, None)
        markup = build_records_root_kb(allow_sync=_can_sync(update, context))
        await query.edit_message_text(_render_root_text(), reply_markup=markup)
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
            "🔎 請輸入要查看的 session 編號\n例如：260323-01\n\n也支援舊的數字 session_id。",
            reply_markup=build_records_result_kb(),
        )
        return

    if action == "delete_prompt":
        context.user_data[UD_RECORDS_STATE] = "await_delete_id"
        await query.edit_message_text(
            "🗑 請輸入要刪除的 session 編號\n例如：260323-01\n\n也支援舊的數字 session_id。\n刪除後無法復原。",
            reply_markup=build_records_result_kb(),
        )
        return

    if action == "sync_firestore":
        try:
            result = sync_sqlite_to_firestore(db_path, root=root, default_timezone=tz)
            text = (
                "☁️ Firestore 雙向同步完成\n\n"
                f"推送活動/記錄：{result.pushed_active}\n"
                f"拉回活動/記錄：{result.pulled_active}\n"
                f"推送刪除：{result.pushed_deleted}\n"
                f"套用遠端刪除：{result.pulled_deleted}\n"
                f"略過：{result.skipped}"
            )
        except Exception:
            text = "❌ Firestore 同步失敗。請檢查伺服器設定與權限。"
        await query.edit_message_text(text, reply_markup=build_records_result_kb())
        return

    detail = _current_detail(context, db_path, user_id)
    if action.startswith("edit_"):
        if not detail:
            await query.edit_message_text("目前沒有可編輯的 session。請先重新查看詳情。", reply_markup=build_records_result_kb())
            return

        markup = build_records_detail_kb(has_attributes=bool(_activity_attr_defs(context, detail.activity_type_id)))
        state_map = {
            "edit_activity": ("await_edit_activity", _render_activity_prompt(context)),
            "edit_parent": ("await_edit_parent", "🔗 請輸入新的父活動 session 編號。\n要清空父活動請輸入 clear。\n不可設成自己。"),
            "edit_start": ("await_edit_start", "🕒 請輸入新的開始時間：\n格式支援：HH:MM / YYYY-MM-DD HH:MM / YYYY/MM/DD HH:MM"),
            "edit_end": ("await_edit_end", "🕘 請輸入新的結束時間：\n格式支援：HH:MM / YYYY-MM-DD HH:MM / YYYY/MM/DD HH:MM\n要改成未結束請輸入 clear。"),
            "edit_note": ("await_edit_note", "📝 請輸入新的備註內容。\n要清空備註請輸入 clear。"),
            "edit_attributes": ("await_edit_attributes", _render_attributes_prompt(context, detail)),
            "edit_segments": ("await_edit_segments", _render_segments_prompt(detail, tz, fmt)),
            "edit_tags": ("await_edit_tags", _render_tags_prompt()),
        }
        if action in state_map:
            state, prompt = state_map[action]
            context.user_data[UD_RECORDS_STATE] = state
            await query.edit_message_text(prompt, reply_markup=markup)
            return


async def on_records_text_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return

    state = context.user_data.get(UD_RECORDS_STATE)
    if state not in {
        "await_custom_range",
        "await_detail_id",
        "await_delete_id",
        "await_edit_activity",
        "await_edit_parent",
        "await_edit_start",
        "await_edit_end",
        "await_edit_note",
        "await_edit_attributes",
        "await_edit_segments",
        "await_edit_tags",
    }:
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
        _set_current_detail(context, None)
        await safe_delete_user_message(update, context)
        if not await safe_edit_ui_message(context, UD_RECORDS_UI, text=out, reply_markup=build_records_result_kb()):
            sent = await update.message.reply_text(out, reply_markup=build_records_result_kb())
            set_ui_message(context, UD_RECORDS_UI, sent.chat_id, sent.message_id)
        return

    if state == "await_detail_id":
        detail = resolve_session_detail_for_user(db_path, user_id, text_in)
        if not detail:
            await safe_delete_user_message(update, context)
            await update.message.reply_text("❌ 找不到這個 session 編號，或它不屬於你。")
            return

        context.user_data.pop(UD_RECORDS_STATE, None)
        await safe_delete_user_message(update, context)
        await _show_detail(context, detail, message=update.message)
        return

    if state == "await_delete_id":
        deleted_detail = delete_session_for_user_by_identifier(db_path, user_id, text_in)
        context.user_data.pop(UD_RECORDS_STATE, None)
        if deleted_detail:
            _set_current_detail(context, None)
        await safe_delete_user_message(update, context)
        msg = (
            f"✅ 已刪除 session={deleted_detail.session_code}\n\n你可以繼續查詢其它資料。"
            if deleted_detail
            else "❌ 找不到這個 session 編號，或它不屬於你。"
        )
        if not await safe_edit_ui_message(context, UD_RECORDS_UI, text=msg, reply_markup=build_records_result_kb()):
            sent = await update.message.reply_text(msg, reply_markup=build_records_result_kb())
            set_ui_message(context, UD_RECORDS_UI, sent.chat_id, sent.message_id)
        return

    detail = _current_detail(context, db_path, user_id)
    if not detail:
        context.user_data.pop(UD_RECORDS_STATE, None)
        await safe_delete_user_message(update, context)
        await update.message.reply_text("❌ 目前沒有可編輯的 session。請先重新查看詳情。")
        return

    current_attrs = list_session_attributes(db_path, detail.session_id)
    current_segments = list_segments_for_session(db_path, detail.session_id)
    current_tags = list_tags_for_session(db_path, detail.session_id)

    try:
        if state == "await_edit_activity":
            resolved = _resolve_activity_input(context, text_in)
            if not resolved:
                raise ValueError("找不到這個活動，請輸入活動 id 或名稱。")
            activity_type_id, _ = resolved
            new_segments = [
                SegmentDraft(
                    session_id=detail.session_id,
                    segment_type=_segment_type_of(activity_type_id),
                    start_ts=seg.start_ts,
                    end_ts=seg.end_ts,
                    note=seg.note,
                )
                for seg in current_segments
            ]
            new_attrs = _prune_attr_rows(context, activity_type_id, current_attrs)
            _persist_record_edit(
                context,
                detail=detail,
                activity_type_id=activity_type_id,
                start_ts=detail.start_ts,
                end_ts=detail.end_ts,
                note=detail.note,
                parent_session_id=detail.parent_session_id,
                attrs=new_attrs,
                segments=new_segments,
                tags=current_tags,
            )
        elif state == "await_edit_parent":
            if text_in.lower() == "clear":
                parent_session_id = None
            else:
                parent_detail = resolve_session_detail_for_user(db_path, user_id, text_in)
                if not parent_detail:
                    raise ValueError("找不到這個父活動 session 編號。")
                if parent_detail.session_id == detail.session_id:
                    raise ValueError("父活動不能設成自己。")
                parent_session_id = parent_detail.session_id
            _persist_record_edit(
                context,
                detail=detail,
                activity_type_id=detail.activity_type_id,
                start_ts=detail.start_ts,
                end_ts=detail.end_ts,
                note=detail.note,
                parent_session_id=parent_session_id,
                attrs=current_attrs,
                segments=current_segments,
                tags=current_tags,
            )
        elif state == "await_edit_start":
            start_ts = parse_user_datetime_to_utc_ts(text_in, tz)
            _persist_record_edit(
                context,
                detail=detail,
                activity_type_id=detail.activity_type_id,
                start_ts=start_ts,
                end_ts=detail.end_ts,
                note=detail.note,
                parent_session_id=detail.parent_session_id,
                attrs=current_attrs,
                segments=current_segments,
                tags=current_tags,
            )
        elif state == "await_edit_end":
            end_ts = None if text_in.lower() == "clear" else parse_user_datetime_to_utc_ts(text_in, tz)
            _persist_record_edit(
                context,
                detail=detail,
                activity_type_id=detail.activity_type_id,
                start_ts=detail.start_ts,
                end_ts=end_ts,
                note=detail.note,
                parent_session_id=detail.parent_session_id,
                attrs=current_attrs,
                segments=current_segments,
                tags=current_tags,
            )
        elif state == "await_edit_note":
            note = None if text_in.lower() == "clear" else text_in
            _persist_record_edit(
                context,
                detail=detail,
                activity_type_id=detail.activity_type_id,
                start_ts=detail.start_ts,
                end_ts=detail.end_ts,
                note=note,
                parent_session_id=detail.parent_session_id,
                attrs=current_attrs,
                segments=current_segments,
                tags=current_tags,
            )
        elif state == "await_edit_attributes":
            new_attrs = _parse_attributes_input(context, detail, text_in)
            _persist_record_edit(
                context,
                detail=detail,
                activity_type_id=detail.activity_type_id,
                start_ts=detail.start_ts,
                end_ts=detail.end_ts,
                note=detail.note,
                parent_session_id=detail.parent_session_id,
                attrs=new_attrs,
                segments=current_segments,
                tags=current_tags,
            )
        elif state == "await_edit_segments":
            new_segments = _parse_segments_input(detail, text_in, tz)
            _persist_record_edit(
                context,
                detail=detail,
                activity_type_id=detail.activity_type_id,
                start_ts=detail.start_ts,
                end_ts=detail.end_ts,
                note=detail.note,
                parent_session_id=detail.parent_session_id,
                attrs=current_attrs,
                segments=new_segments,
                tags=current_tags,
            )
        elif state == "await_edit_tags":
            new_tags = _parse_tags_input(detail, text_in)
            _persist_record_edit(
                context,
                detail=detail,
                activity_type_id=detail.activity_type_id,
                start_ts=detail.start_ts,
                end_ts=detail.end_ts,
                note=detail.note,
                parent_session_id=detail.parent_session_id,
                attrs=current_attrs,
                segments=current_segments,
                tags=new_tags,
            )
        else:
            return
    except Exception as exc:
        await safe_delete_user_message(update, context)
        await update.message.reply_text(f"❌ {exc}")
        return

    context.user_data.pop(UD_RECORDS_STATE, None)
    await safe_delete_user_message(update, context)
    refreshed = get_session_detail(db_path, user_id, detail.session_id)
    if not refreshed:
        await update.message.reply_text("❌ 這筆 session 目前已不存在。")
        return
    await _show_detail(context, refreshed, message=update.message)
