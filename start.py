"""
/start handler — entry point for the bot.
"""

from __future__ import annotations

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from logger import get_logger
from services.permissions import build_add_url

logger = get_logger(__name__)

SUPPORT_URL = "https://t.me/SHUBHxSELLER"


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    me      = await context.bot.get_me()
    add_url = build_add_url(me.username)

    text = (
        "🛡️ *Admin Guard Bot*\n\n"
        "This bot protects your channel by automatically demoting any admin "
        "who touches a join request — approve or dismiss.\n\n"
        "*How it works:*\n"
        "1️⃣ Add the bot as admin to your channel\n"
        "2️⃣ Promote team members through the Dashboard\n"
        "3️⃣ The bot watches 24/7 — any admin who handles a join request is instantly demoted\n"
        "4️⃣ You stay in full control\n\n"
        "Tap a button below to get started.\n\n"
        "👨‍💻 *DEVELOPER* ~ @SHUBHxSELLER"
    )

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("🚀 Add Me to Your Channel", url=add_url)],
        [InlineKeyboardButton("🏠 Dashboard", callback_data="dashboard")],
        [InlineKeyboardButton("💬 Support", url=SUPPORT_URL)],
    ])

    await update.message.reply_text(text, parse_mode="Markdown", reply_markup=keyboard)
