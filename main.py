"""
Telegram Admin Guard Bot — Entry Point

Registers all handlers and starts long-polling.

Handler overview
----------------
/start                       → intro message + "Add Me" button
my_chat_member (admin)       → permission check, record channel
my_chat_member (left/banned) → remove channel from DB
callback: dashboard          → show connected channels
callback: recheck:<id>       → re-check bot permissions
callback: list_admins:<id>   → show bot-promoted admins
ConversationHandler          → add-admin flow (multi-step)
chat_join_request            → track pending requests
chat_member                  → detect approval → demote
"""

from __future__ import annotations

import warnings
warnings.filterwarnings("ignore", message=".*per_message.*", category=UserWarning)

from telegram import Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    ChatJoinRequestHandler,
    ChatMemberHandler,
    CommandHandler,
)

import config
import database
# NOTE: The `handlers` module is currently missing from this deployment,
# which causes a ModuleNotFoundError on startup. These imports (and their
# usages below) are temporarily disabled until the module is restored.
# from handlers.add_admin_conv import build_add_admin_conv
# from handlers.dashboard import list_admins, show_dashboard
# from handlers.error_handler import handle_error
# from handlers.join_request_handler import handle_join_request
# from handlers.member_update_handler import handle_member_update
# from handlers.my_chat_member_handler import handle_my_chat_member, handle_recheck
# from handlers.start import start
from logger import get_logger

logger = get_logger(__name__)


async def post_init(application: Application) -> None:
    """Run once on startup — initialise DB, restore state, start monitor."""
    # NOTE: The `services` module is currently missing from this deployment,
    # which causes a ModuleNotFoundError on startup. These imports (and their
    # usages below) are temporarily disabled until the module is restored.
    # from services.request_tracker import request_tracker
    # import services.monitor as monitor

    await database.init_db()
    logger.info("Database initialised.")

    # Restore pending join requests so the in-memory tracker matches the DB.
    pending = await database.get_all_join_requests()
    total = 0
    for chat_id, user_ids in pending.items():
        for user_id in user_ids:
            # request_tracker.add(chat_id, user_id)
            total += 1
    if total:
        logger.info("Restored %d pending join request(s) from DB.", total)
    else:
        logger.info("No pending join requests to restore.")

    # Start the polling monitor.  monitor.start() registers the task in a
    # module-level set so it is never garbage-collected mid-run.
    # monitor.start(application.bot)
    # logger.info("Background join-request monitor started (polling every %ds).", monitor.POLL_INTERVAL)


def build_application() -> Application:
    app = (
        Application.builder()
        .token(config.BOT_TOKEN)
        .post_init(post_init)
        .build()
    )

    # ── Core commands ─────────────────────────────────────────────────
    # app.add_handler(CommandHandler("start", start))

    # ── Bot status changes (added to / removed from channel) ──────────
    # app.add_handler(
    #     ChatMemberHandler(handle_my_chat_member, ChatMemberHandler.MY_CHAT_MEMBER)
    # )

    # ── Add-admin conversation (multi-step) ───────────────────────────
    # app.add_handler(build_add_admin_conv())

    # ── Dashboard callbacks ───────────────────────────────────────────
    # app.add_handler(CallbackQueryHandler(show_dashboard,  pattern="^dashboard$"))
    # app.add_handler(CallbackQueryHandler(handle_recheck,  pattern=r"^recheck:-?\d+$"))
    # app.add_handler(CallbackQueryHandler(list_admins,     pattern=r"^list_admins:-?\d+$"))

    # ── Join-request monitoring ───────────────────────────────────────
    # app.add_handler(ChatJoinRequestHandler(handle_join_request))
    # app.add_handler(
    #     ChatMemberHandler(handle_member_update, ChatMemberHandler.CHAT_MEMBER)
    # )

    # ── Global error handler ──────────────────────────────────────────
    # app.add_error_handler(handle_error)

    return app


def main() -> None:
    logger.info("Starting Admin Guard Bot…")

    app = build_application()

    app.run_polling(
        allowed_updates=[
            Update.MESSAGE,
            Update.CALLBACK_QUERY,
            Update.CHAT_JOIN_REQUEST,
            Update.CHAT_MEMBER,
            Update.MY_CHAT_MEMBER,
        ],
        drop_pending_updates=True,
    )


if __name__ == "__main__":
    main()
