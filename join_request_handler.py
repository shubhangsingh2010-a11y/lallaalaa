"""
Join Request Handler — tracks every incoming join request.

When an admin later approves a request, the member_update_handler
looks up this tracker to confirm it was a join-request approval
(not a manual "add member" action) and identifies the approver.
"""

from __future__ import annotations

from telegram import Update
from telegram.ext import ContextTypes

import database
from logger import get_logger
from services.request_tracker import request_tracker

logger = get_logger(__name__)


async def handle_join_request(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    req = update.chat_join_request
    if req is None:
        return

    chat_id    = req.chat.id
    user_id    = req.from_user.id
    user_name  = req.from_user.full_name
    chat_title = req.chat.title or str(chat_id)

    # Add to both in-memory tracker AND database so the record
    # survives bot restarts between request arrival and approval.
    request_tracker.add(chat_id, user_id)
    await database.add_join_request(chat_id, user_id)

    logger.info(
        "Join request tracked — chat: '%s' (%d) | user: '%s' (%d) | "
        "pending in chat: %d",
        chat_title, chat_id,
        user_name, user_id,
        request_tracker.pending_count(chat_id),
    )
