from __future__ import annotations

from telegram.ext import Application, CallbackQueryHandler, CommandHandler, MessageHandler, filters

from .handlers.menu import cmd_start, cmd_menu, on_menu_callback
from .handlers.fallback import on_unknown
from .handlers.tracking import build_conversation_handler as build_tracking_conversation
from .handlers.error import on_error

from .handlers.daily_record import on_daily_callback, on_daily_time_input
from .handlers.history import on_history_callback, cmd_history, on_history_text_input
from .handlers.records import on_records_callback, on_records_text_input, cmd_records
from .handlers.sleep import on_sleep_callback, on_sleep_text_input
from .handlers.wage import on_wage_callback, on_pick_date_input, on_import_input, cmd_wage
from .handlers.quote import on_quote_callback


def _utility_text_router(update, context):
    # wage text flow
    wage_state = context.user_data.get("_wage_state")
    if wage_state == 0:  # W_PICK_DATE
        return on_pick_date_input(update, context)
    if wage_state == 1:  # W_IMPORT_INPUT
        return on_import_input(update, context)

    # history custom range flow
    hist_state = context.user_data.get("_hist_state")
    if hist_state == "await_custom_range":
        return on_history_text_input(update, context)

    daily_state = context.user_data.get("_daily_state")
    if daily_state == "await_time":
        return on_daily_time_input(update, context)

    records_state = context.user_data.get("_records_state")
    if records_state in {
        "await_custom_range",
        "await_detail_id",
        "await_delete_id",
        "await_edit_activity",
        "await_edit_start",
        "await_edit_end",
        "await_edit_note",
        "await_edit_parent",
        "await_edit_attributes",
        "await_edit_segments",
        "await_edit_tags",
    }:
        return on_records_text_input(update, context)

    sleep_state = context.user_data.get("_sleep_state")
    if sleep_state in {"await_start", "await_end", "await_note"}:
        return on_sleep_text_input(update, context)

    return None


def register_handlers(app: Application) -> None:
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("menu", cmd_menu))

    # always-available utilities
    app.add_handler(CommandHandler("history", cmd_history))
    app.add_handler(CommandHandler("wage", cmd_wage))
    app.add_handler(CommandHandler("records", cmd_records))

    app.add_handler(build_tracking_conversation())

    # callbacks
    app.add_handler(CallbackQueryHandler(on_quote_callback, pattern=r"^quote:"))
    app.add_handler(CallbackQueryHandler(on_wage_callback, pattern=r"^wage:"))
    app.add_handler(CallbackQueryHandler(on_daily_callback, pattern=r"^daily:"))
    app.add_handler(CallbackQueryHandler(on_history_callback, pattern=r"^hist:"))
    app.add_handler(CallbackQueryHandler(on_records_callback, pattern=r"^records:"))
    app.add_handler(CallbackQueryHandler(on_sleep_callback, pattern=r"^sleep:"))

    # utility text input router (must be before fallback)
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, _utility_text_router), group=0)

    # menu callbacks
    app.add_handler(CallbackQueryHandler(on_menu_callback, pattern=r"^menu:(open|leaf|back):"))

    app.add_handler(MessageHandler(filters.ALL, on_unknown))

    app.add_error_handler(on_error)
