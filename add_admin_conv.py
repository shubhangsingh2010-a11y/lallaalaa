"""
Add Admin — ConversationHandler

Flow
----
1. Owner taps [✅ Add Admin] on dashboard   → WAITING_FOR_USER
2. Owner sends @username or user-id          → SELECTING_PERMISSION
3. Owner taps a permission button            → CONFIRM_MORE
4. Owner taps [✅ Add More] or [✅ Done]
   - Add More → SELECTING_PERMISSION (remaining perms shown)
   - Done     → bot promotes the user, conversation ends

Side-flow (Get Admin User ID)
------------------------------
A. Owner taps [🔷 Get Admin User ID]          → WAITING_FOR_USERNAME_LOOKUP
B. Owner forwards a message from the target
   OR sends a @username / numeric ID           → bot replies with numeric ID in monospace
C. Owner taps [🔷 Back to Add Admin]          → back to WAITING_FOR_USER

Color scheme
------------
✅  — positive actions (promote, add, done, add more, found)
🔷  — navigation / lookup (back, dashboard, get user id)
❌  — cancel / abort / error
"""

from __future__ import annotations

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    MessageOriginUser,
    Update,
)
from telegram.constants import ChatMemberStatus
from telegram.error import BadRequest, TelegramError
from telegram.ext import (
    CallbackQueryHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)

import database
from logger import get_logger
from services.admin_manager import promote_admin
from services.permissions import ALL_PERM_KEYS, PERMISSIONS

logger = get_logger(__name__)

# ── Conversation states ───────────────────────────────────────────────
WAITING_FOR_USER, SELECTING_PERMISSION, CONFIRM_MORE, WAITING_FOR_USERNAME_LOOKUP = range(4)

# context.user_data keys
_CHAT_ID      = "_add_admin_chat_id"
_TARGET_ID    = "_add_admin_target_id"
_TARGET_NAME  = "_add_admin_target_name"
_SELECTED     = "_add_admin_selected_perms"


# ── Helpers ───────────────────────────────────────────────────────────

def _perm_keyboard(excluded: list[str]) -> InlineKeyboardMarkup:
    """Inline keyboard with permissions not yet selected."""
    available = [k for k in ALL_PERM_KEYS if k not in excluded]
    rows = []
    for key in available:
        rows.append([InlineKeyboardButton(
            f"🔓 {PERMISSIONS[key]}",
            callback_data=f"perm:{key}",
        )])
    rows.append([InlineKeyboardButton("❌ Cancel", callback_data="add_admin_cancel")])
    return InlineKeyboardMarkup(rows)


def _mono_perm_list(excluded: list[str]) -> str:
    available = [PERMISSIONS[k] for k in ALL_PERM_KEYS if k not in excluded]
    return "\n".join(f"• `{p}`" for p in available)


def _entry_keyboard(chat_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🆔 Get Admin User ID", callback_data=f"lookup_uid:{chat_id}")],
        [InlineKeyboardButton("❌ Cancel",            callback_data="add_admin_cancel")],
    ])


async def _safe_delete(message: Message) -> None:
    try:
        await message.delete()
    except TelegramError:
        pass


# ── Entry point ───────────────────────────────────────────────────────

async def entry(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()

    chat_id = int(query.data.split(":")[1])
    context.user_data[_CHAT_ID]     = chat_id
    context.user_data[_TARGET_ID]   = None
    context.user_data[_TARGET_NAME] = None
    context.user_data[_SELECTED]    = []

    try:
        chat       = await context.bot.get_chat(chat_id)
        chat_title = chat.title or str(chat_id)
    except Exception:
        chat_title = str(chat_id)

    await query.edit_message_text(
        f"✅ *Add Admin — {chat_title}*\n\n"
        "Send the *@username* or *numeric User ID* of the person you want to promote.\n\n"
        "_(They must already be a member of the channel.)_\n\n"
        "💡 Don't know their ID? Tap *Get Admin User ID* below.",
        parse_mode="Markdown",
        reply_markup=_entry_keyboard(chat_id),
    )
    return WAITING_FOR_USER


# ── Step 1: receive user input ────────────────────────────────────────

async def receive_user(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text     = update.message.text.strip()
    chat_id: int = context.user_data[_CHAT_ID]

    await _safe_delete(update.message)

    _cancel_kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("❌ Cancel", callback_data="add_admin_cancel")],
    ])

    stripped  = text.lstrip("@")
    is_number = stripped.lstrip("-").isdigit()

    try:
        if is_number:
            user_id     = int(stripped)
            chat_member = await context.bot.get_chat_member(chat_id, user_id)
        else:
            try:
                resolved    = await context.bot.get_chat(f"@{stripped}")
                user_id     = resolved.id
                chat_member = await context.bot.get_chat_member(chat_id, user_id)
            except TelegramError:
                await context.bot.send_message(
                    update.effective_chat.id,
                    f"❌ Could not resolve <b>@{stripped}</b>.\n\n"
                    "Telegram only allows bots to look up usernames for public groups/channels. "
                    "For regular users, send their <b>numeric User ID</b> instead.\n\n"
                    "💡 Use <b>Get Admin User ID</b> to find it — forward any message from "
                    "that person and the bot will read their ID instantly.",
                    parse_mode="HTML",
                    reply_markup=_cancel_kb,
                    disable_web_page_preview=True,
                )
                return WAITING_FOR_USER

    except TelegramError as exc:
        logger.warning("Could not resolve user from input %r: %s", text, exc)
        await context.bot.send_message(
            update.effective_chat.id,
            "❌ Could not find that user. Check the ID or username and try again.",
            reply_markup=_cancel_kb,
        )
        return WAITING_FOR_USER

    if chat_member.status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER):
        await context.bot.send_message(
            update.effective_chat.id,
            "⚠️ That user is already an administrator in this channel.",
            reply_markup=_cancel_kb,
        )
        return WAITING_FOR_USER

    if chat_member.status in (ChatMemberStatus.LEFT, ChatMemberStatus.BANNED):
        await context.bot.send_message(
            update.effective_chat.id,
            "⚠️ That user is not a member of the channel.\n"
            "They must join first before being promoted.",
            reply_markup=_cancel_kb,
        )
        return WAITING_FOR_USER

    user         = chat_member.user
    display_name = f"@{user.username}" if user.username else user.full_name

    context.user_data[_TARGET_ID]   = user.id
    context.user_data[_TARGET_NAME] = display_name

    await context.bot.send_message(
        update.effective_chat.id,
        f"✅ Found: *{display_name}*\n\n"
        "Select the permissions to grant, *one at a time*:\n\n"
        f"{_mono_perm_list([])}",
        parse_mode="Markdown",
        reply_markup=_perm_keyboard([]),
    )
    return SELECTING_PERMISSION


# ── Step 2: owner taps a permission ──────────────────────────────────

async def select_permission(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()

    perm_key       = query.data.split(":", 1)[1]
    selected: list = context.user_data.setdefault(_SELECTED, [])

    if perm_key not in selected:
        selected.append(perm_key)

    label         = PERMISSIONS[perm_key]
    chosen_labels = [PERMISSIONS[k] for k in selected]
    chosen_str    = "\n".join(f"  ✅ `{p}`" for p in chosen_labels)

    await query.edit_message_text(
        f"*Permission added:* `{label}`\n\n"
        f"*Selected so far:*\n{chosen_str}\n\n"
        "Add another permission or tap Done.",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("➕ Add More Permissions", callback_data="perm_add_more")],
            [InlineKeyboardButton("🎯 Done",                 callback_data="perm_done")],
        ]),
    )
    return CONFIRM_MORE


# ── Step 3a: add more ─────────────────────────────────────────────────

async def add_more(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()

    selected: list = context.user_data.get(_SELECTED, [])
    remaining      = [k for k in ALL_PERM_KEYS if k not in selected]

    if not remaining:
        await query.edit_message_text(
            "All available permissions have been selected. Tap *Done* to promote.",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🎯 Done", callback_data="perm_done")],
            ]),
        )
        return CONFIRM_MORE

    await query.edit_message_text(
        f"Select another permission:\n\n{_mono_perm_list(selected)}",
        parse_mode="Markdown",
        reply_markup=_perm_keyboard(selected),
    )
    return SELECTING_PERMISSION


# ── Step 3b: done — promote ───────────────────────────────────────────

async def finalize(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()

    chat_id      = context.user_data[_CHAT_ID]
    user_id      = context.user_data[_TARGET_ID]
    display_name = context.user_data[_TARGET_NAME]
    selected     = context.user_data.get(_SELECTED, [])

    if not selected:
        await query.edit_message_text(
            "⚠️ No permissions selected. Please select at least one.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("◀️ Go Back", callback_data="perm_add_more")],
                [InlineKeyboardButton("❌ Cancel",  callback_data="add_admin_cancel")],
            ]),
        )
        return CONFIRM_MORE

    await query.edit_message_text("⏳ Promoting admin…")

    success = await promote_admin(context.bot, chat_id, user_id, selected)

    if success:
        chosen_labels = [PERMISSIONS[k] for k in selected]
        perms_str     = "\n".join(f"  ✅ `{p}`" for p in chosen_labels)

        await database.add_promoted_admin(chat_id, user_id, display_name, selected)

        try:
            chat       = await context.bot.get_chat(chat_id)
            chat_title = chat.title or str(chat_id)
        except Exception:
            chat_title = str(chat_id)

        await query.edit_message_text(
            f"✅ *{display_name}* promoted in *{chat_title}*\n\n"
            f"*Granted permissions:*\n{perms_str}\n\n"
            "The bot is monitoring this admin. If they touch any join request they will be immediately demoted.",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🏠 Dashboard", callback_data="dashboard")],
            ]),
        )
    else:
        await query.edit_message_text(
            "❌ Promotion failed. Make sure the bot has *Add New Admins* permission.",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🏠 Dashboard", callback_data="dashboard")],
            ]),
        )

    _clear(context)
    return ConversationHandler.END


# ── Cancel ────────────────────────────────────────────────────────────

async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    _clear(context)
    await query.edit_message_text(
        "❌ Operation cancelled.",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("🏠 Dashboard", callback_data="dashboard")],
        ]),
    )
    return ConversationHandler.END


# ── Get Admin User ID side-flow ───────────────────────────────────────

async def start_lookup(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Owner tapped 'Get Admin User ID' — show lookup instructions."""
    query = update.callback_query
    await query.answer()

    await query.edit_message_text(
        "🔷 *Get Admin User ID*\n\n"
        "The most reliable method:\n"
        "➡️ *Forward any message from that person* to this chat.\n"
        "The bot will instantly read their User ID.\n\n"
        "You can also send their *@username* — this works for bots and public channels, "
        "but may fail for private users.\n\n"
        "_Forward a message or type a @username now._",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("◀️ Back", callback_data="lookup_back")],
        ]),
    )
    return WAITING_FOR_USERNAME_LOOKUP


async def receive_lookup_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """
    Handle the lookup response. Accepts two input types:

    1. Forwarded message — always works, reads user ID from forward_origin.
    2. Text (@username or numeric ID) — fallback; username lookup only works
       reliably for bots and public groups/channels.
    """
    message = update.message

    _back_kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("◀️ Back to Add Admin", callback_data="lookup_back")],
    ])
    _retry_kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("◀️ Back", callback_data="lookup_back")],
    ])

    # ── Path 1: Forwarded message (most reliable) ─────────────────────
    if message.forward_origin is not None:
        origin = message.forward_origin

        if isinstance(origin, MessageOriginUser):
            user = origin.sender_user
            uid  = user.id
            name = user.full_name
            uname_str = f"@{user.username}" if user.username else "_(no username)_"

            await message.reply_text(
                f"✅ *{name}*\n"
                f"Username: {uname_str}\n\n"
                f"*User ID* (tap to copy):\n`{uid}`\n\n"
                "_Copy the ID above, then tap Back to add them as admin._",
                parse_mode="Markdown",
                reply_markup=_back_kb,
            )
        else:
            # Hidden user privacy or channel forward — ID is not exposed
            await message.reply_text(
                "⚠️ *Privacy settings active.*\n\n"
                "This user has disabled forwarding, so their ID cannot be read "
                "from a forwarded message.\n\n"
                "Ask them to message @userinfobot to get their own numeric ID, "
                "then send it to you directly.",
                parse_mode="Markdown",
                reply_markup=_retry_kb,
            )

        return WAITING_FOR_USERNAME_LOOKUP

    # ── Path 2: Text input ────────────────────────────────────────────
    raw      = message.text.strip()
    stripped = raw.lstrip("@")

    await _safe_delete(message)

    # Numeric ID submitted directly — return as-is
    if stripped.lstrip("-").isdigit():
        uid = int(stripped)
        await context.bot.send_message(
            message.chat_id,
            f"✅ *User ID* (tap to copy):\n`{uid}`\n\n"
            "_Copy the ID above, then tap Back to add them as admin._",
            parse_mode="Markdown",
            reply_markup=_back_kb,
        )
        return WAITING_FOR_USERNAME_LOOKUP

    # @username lookup via getChat (works for bots / public channels)
    try:
        resolved  = await context.bot.get_chat(f"@{stripped}")
        uid       = resolved.id
        full_name = resolved.full_name or f"@{stripped}"
        uname_str = f"@{resolved.username}" if resolved.username else "_(no username)_"

        await context.bot.send_message(
            message.chat_id,
            f"✅ *{full_name}*\n"
            f"Username: {uname_str}\n\n"
            f"*User ID* (tap to copy):\n`{uid}`\n\n"
            "_Copy the ID above, then tap Back to add them as admin._",
            parse_mode="Markdown",
            reply_markup=_back_kb,
        )
    except TelegramError:
        logger.info("Username lookup failed for @%s — advising forward method", stripped)
        await context.bot.send_message(
            message.chat_id,
            f"❌ *@{stripped}* could not be resolved.\n\n"
            "Username lookup only works for bots and public groups/channels. "
            "For regular private users, use the forward method instead:\n\n"
            "➡️ *Forward any message from that person* to this chat and the bot "
            "will read their User ID instantly.",
            parse_mode="Markdown",
            reply_markup=_retry_kb,
        )

    return WAITING_FOR_USERNAME_LOOKUP


async def lookup_back(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Return to the Add Admin entry screen."""
    query = update.callback_query
    await query.answer()

    chat_id: int = context.user_data[_CHAT_ID]

    try:
        chat       = await context.bot.get_chat(chat_id)
        chat_title = chat.title or str(chat_id)
    except Exception:
        chat_title = str(chat_id)

    await query.edit_message_text(
        f"✅ *Add Admin — {chat_title}*\n\n"
        "Send the *@username* or *numeric User ID* of the person you want to promote.\n\n"
        "_(They must already be a member of the channel.)_\n\n"
        "💡 Don't know their ID? Tap *Get Admin User ID* below.",
        parse_mode="Markdown",
        reply_markup=_entry_keyboard(chat_id),
    )
    return WAITING_FOR_USER


# ── Shared helper ─────────────────────────────────────────────────────

def _clear(context: ContextTypes.DEFAULT_TYPE) -> None:
    for key in (_CHAT_ID, _TARGET_ID, _TARGET_NAME, _SELECTED):
        context.user_data.pop(key, None)


# ── Build the ConversationHandler ─────────────────────────────────────

def build_add_admin_conv() -> ConversationHandler:
    return ConversationHandler(
        entry_points=[
            CallbackQueryHandler(entry, pattern=r"^add_admin:-?\d+$"),
        ],
        states={
            WAITING_FOR_USER: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, receive_user),
                CallbackQueryHandler(start_lookup, pattern=r"^lookup_uid:-?\d+$"),
                CallbackQueryHandler(cancel,       pattern="^add_admin_cancel$"),
            ],
            SELECTING_PERMISSION: [
                CallbackQueryHandler(select_permission, pattern=r"^perm:[a-z_]+$"),
                CallbackQueryHandler(cancel,            pattern="^add_admin_cancel$"),
            ],
            CONFIRM_MORE: [
                CallbackQueryHandler(add_more, pattern="^perm_add_more$"),
                CallbackQueryHandler(finalize, pattern="^perm_done$"),
                CallbackQueryHandler(cancel,   pattern="^add_admin_cancel$"),
            ],
            WAITING_FOR_USERNAME_LOOKUP: [
                # Forwarded messages — primary method, always reliable
                MessageHandler(filters.FORWARDED,            receive_lookup_input),
                # Text fallback — @username or numeric ID
                MessageHandler(filters.TEXT & ~filters.COMMAND, receive_lookup_input),
                CallbackQueryHandler(lookup_back, pattern="^lookup_back$"),
                CallbackQueryHandler(cancel,      pattern="^add_admin_cancel$"),
            ],
        },
        fallbacks=[
            CallbackQueryHandler(cancel, pattern="^add_admin_cancel$"),
        ],
    )
