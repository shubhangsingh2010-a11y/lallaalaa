"""
MY_CHAT_MEMBER handler — fires when the bot's own status changes in a chat.

Used to detect:
  - Bot promoted to admin  → record channel, check permissions, report to owner
  - Bot removed / demoted  → delete channel record

Color scheme
------------
✅  — positive / action (all good, re-check)
🔷  — navigation (dashboard, back)
"""

from __future__ import annotations

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatMemberStatus
from telegram.error import BadRequest
from telegram.ext import ContextTypes

import database
from logger import get_logger
from services.permissions import (
    all_granted,
    build_add_url,
    check_bot_permissions,
    format_permission_report,
    missing_labels,
)

logger = get_logger(__name__)


async def handle_my_chat_member(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    evt = update.my_chat_member
    if evt is None:
        return

    chat       = evt.chat
    from_user  = evt.from_user
    new_member = evt.new_chat_member

    # ── Bot promoted to admin ─────────────────────────────────────────
    if new_member.status == ChatMemberStatus.ADMINISTRATOR:
        await database.add_channel(from_user.id, chat.id, chat.title or str(chat.id))

        perm_status = check_bot_permissions(new_member)
        report      = format_permission_report(perm_status)

        if all_granted(perm_status):
            status_line = (
                "\n\n✅ *All permissions granted!*\n"
                "The bot is now active and monitoring your channel."
            )
        else:
            missing      = missing_labels(perm_status)
            missing_list = "\n".join(f"• {p}" for p in missing)
            status_line  = (
                f"\n\n⚠️ *Missing permissions:*\n{missing_list}\n\n"
                "Please grant every required administrator permission before continuing."
            )

        msg = (
            f"📢 *Bot added to:* {chat.title}\n\n"
            f"*Permission check:*\n{report}"
            f"{status_line}"
        )

        try:
            keyboard = InlineKeyboardMarkup([
                [InlineKeyboardButton("🏠 Open Dashboard",       callback_data="dashboard")],
                [InlineKeyboardButton("🔄 Re-check Permissions", callback_data=f"recheck:{chat.id}")],
            ])
            await context.bot.send_message(
                from_user.id,
                msg,
                parse_mode="Markdown",
                reply_markup=keyboard,
            )
        except Exception as exc:
            logger.warning("Could not DM user %d: %s", from_user.id, exc)

        logger.info(
            "Bot added as admin in chat '%s' (%d) by user %d",
            chat.title, chat.id, from_user.id,
        )

    # ── Bot removed or demoted ────────────────────────────────────────
    elif new_member.status in (ChatMemberStatus.LEFT, ChatMemberStatus.BANNED, "restricted"):
        await database.remove_channel(chat.id)
        logger.info(
            "Bot removed from chat '%s' (%d) — channel record deleted.",
            chat.title, chat.id,
        )


async def handle_recheck(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Callback: re-check the bot's permissions in a specific channel."""
    query = update.callback_query
    await query.answer()

    chat_id = int(query.data.split(":")[1])

    try:
        bot_member = await context.bot.get_chat_member(chat_id, context.bot.id)
    except Exception as exc:
        await query.edit_message_text(f"❌ Could not fetch bot status: {exc}")
        return

    perm_status = check_bot_permissions(bot_member)
    report      = format_permission_report(perm_status)

    if all_granted(perm_status):
        status_line = "\n\n✅ *All permissions granted!* The bot is fully active."
    else:
        missing      = missing_labels(perm_status)
        missing_list = "\n".join(f"• {p}" for p in missing)
        status_line  = (
            f"\n\n⚠️ *Still missing:*\n{missing_list}\n\n"
            "Please grant all permissions and re-check again."
        )

    try:
        chat       = await context.bot.get_chat(chat_id)
        chat_title = chat.title or str(chat_id)
    except Exception:
        chat_title = str(chat_id)

    new_text = (
        f"📢 *{chat_title}*\n\n*Permission check:*\n{report}{status_line}"
    )
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("🔄 Re-check Again", callback_data=f"recheck:{chat_id}")],
        [InlineKeyboardButton("🏠 Dashboard",      callback_data="dashboard")],
    ])

    try:
        await query.edit_message_text(
            new_text,
            parse_mode="Markdown",
            reply_markup=keyboard,
        )
    except BadRequest as exc:
        if "not modified" in str(exc).lower():
            # Content is unchanged — silently ignore
            pass
        else:
            raise
