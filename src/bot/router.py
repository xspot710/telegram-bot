from __future__ import annotations

from telegram.ext import Application, CallbackQueryHandler, CommandHandler, MessageHandler, filters

from .handlers.menu import cmd_start, cmd_menu, on_menu_callback
from .handlers.fallback import on_unknown
from .handlers.tracking import build_conversation_handler
from .handlers.error import on_error
from .handlers.daily_record import on_daily_callback
from .handlers.history import on_history_callback


def register_handlers(app: Application) -> None:
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("menu", cmd_menu))

    # tracking conversation
    app.add_handler(build_conversation_handler())

    # daily / history callbacks (must be before generic menu if patterns overlap; they don't, but keep tidy)
    app.add_handler(CallbackQueryHandler(on_daily_callback, pattern=r"^daily:"))
    app.add_handler(CallbackQueryHandler(on_history_callback, pattern=r"^hist:"))

    # menu callbacks
    app.add_handler(CallbackQueryHandler(on_menu_callback, pattern=r"^menu:(open|leaf|back):"))

    # fallback
    app.add_handler(MessageHandler(filters.ALL, on_unknown))

    # global error handler
    app.add_error_handler(on_error)