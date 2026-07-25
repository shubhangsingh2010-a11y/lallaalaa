"""
Dashboard handler — shows connected channels and action buttons.
"""

from __future__ import annotations

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

import database
from logger import get_logger
from services.permissions import build_add_url

logger = get_logger(__name__)

SUPPORT_URL = "https://t.me/SHUBHxSELLER"


async def show_dashboard(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if query:
        await query.answer()

    user_id  = update.effective_user.id
    channels = await database.get_channels(user_id)

    me      = await context.bot.get_me()
    add_url = build_add_url(me.username)

    if not channels:
        text = (
            "🏠 *Dashboard*\n\n"
            "You haven't connected any channels yet.\n"
            "Tap the button below to add the bot to your channel."
        )
        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("🔗 Add Channel", url=add_url)],
            [InlineKeyboardButton("💬 Support", url=SUPPORT_URL)],
        ])
    else:
        text = "🏠 *Dashboard*\n\nYour connected channels:\n"
        rows: list[list[InlineKeyboardButton]] = []

        for ch in channels:
            cid   = ch["chat_id"]
            title = ch["chat_title"]
            rows.append([
                InlineKeyboardButton(f"📢 {title}", callback_data=f"recheck:{cid}"),
            ])
            rows.append([
                InlineKeyboardButton("⚡ Add Admin",    callback_data=f"add_admin:{cid}"),
                InlineKeyboardButton("👥 View Admins",  callback_data=f"list_admins:{cid}"),
            ])

        rows.append([InlineKeyboardButton("🔗 Add Channel", url=add_url)])
        rows.append([InlineKeyboardButton("💬 Support", url=SUPPORT_URL)])
        keyboard = InlineKeyboardMarkup(rows)

    send = query.edit_message_text if query else update.message.reply_text
    await send(text, parse_mode="Markdown", reply_markup=keyboard)


async def list_admins(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show admins the bot has promoted in a channel."""
    query = update.callback_query
    await query.answer()

    chat_id = int(query.data.split(":")[1])
    admins  = await database.get_promoted_admins(chat_id)

    try:
        chat       = await context.bot.get_chat(chat_id)
        chat_title = chat.title or str(chat_id)
    except Exception:
        chat_title = str(chat_id)

    if not admins:
        text = f"📢 *{chat_title}*\n\nNo admins have been promoted through the bot yet."
    else:
        from services.permissions import PERMISSIONS
        lines = [f"📢 *{chat_title}* — Bot-promoted admins:\n"]
        for i, a in enumerate(admins, 1):
            perm_labels = [PERMISSIONS.get(p, p) for p in a["permissions"]]
            perms_str   = ", ".join(perm_labels) if perm_labels else "none"
            name        = a["display_name"] or str(a["user_id"])
            lines.append(f"*{i}.* {name}\n    `{perms_str}`")
        text = "\n".join(lines)

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("◀️ Back", callback_data="dashboard")],
    ])
    await query.edit_message_text(text, parse_mode="Markdown", reply_markup=keyboard)
