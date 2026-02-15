from __future__ import annotations

from telegram.ext import Application, CallbackQueryHandler, CommandHandler, MessageHandler, filters

from .handlers.menu import cmd_start, cmd_menu, on_menu_callback
from .handlers.fallback import on_unknown
from .ui.keyboards import CB_MENU


def register_handlers(app: Application) -> None:
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("menu", cmd_menu))

    # main menu callback
    app.add_handler(CallbackQueryHandler(on_menu_callback, pattern=f"^{CB_MENU}:"))

    # fallback
    app.add_handler(MessageHandler(filters.ALL, on_unknown))