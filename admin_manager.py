"""
Admin promotion and demotion service.

All promotions go through promote_admin() so the bot is the one
doing the promotion — Telegram only lets a bot demote admins it
personally promoted.

Critical: promote_admin() explicitly sets EVERY boolean permission
to True or False so Telegram never auto-grants an unselected permission
(e.g. can_restrict_members / Ban Users).
"""

from __future__ import annotations

from telegram import Bot
from telegram.error import TelegramError

from logger import get_logger

logger = get_logger(__name__)

# Every boolean permission accepted by promoteChatMember.
# Keep this in sync with services/permissions.py :: PERMISSIONS.
_ALL_BOOLEAN_PERMS: list[str] = [
    "can_manage_chat",
    "can_post_messages",
    "can_edit_messages",
    "can_delete_messages",
    "can_manage_video_chats",
    "can_restrict_members",   # Ban & Restrict Members
    "can_promote_members",    # Add New Admins
    "can_change_info",
    "can_invite_users",
    "can_pin_messages",
    "can_post_stories",
    "can_edit_stories",
    "can_delete_stories",
]


async def promote_admin(
    bot: Bot,
    chat_id: int,
    user_id: int,
    permissions: list[str],
) -> bool:
    """
    Grant exactly the requested permissions to user_id in chat_id.

    Every boolean permission is passed explicitly (True if selected,
    False otherwise) so Telegram cannot silently inherit or default-enable
    any permission that the owner did not choose.
    """
    selected = set(permissions)
    is_anon  = "is_anonymous" in selected

    # Build a complete kwargs dict: True for selected, False for everything else.
    kwargs: dict[str, bool] = {
        key: (key in selected) for key in _ALL_BOOLEAN_PERMS
    }

    try:
        await bot.promote_chat_member(
            chat_id=chat_id,
            user_id=user_id,
            is_anonymous=is_anon,
            **kwargs,
        )
        logger.info(
            "Promoted user %d in chat %d | granted: %s",
            user_id, chat_id,
            [k for k in selected if k != "is_anonymous"],
        )
        return True
    except TelegramError as exc:
        logger.error(
            "Failed to promote user %d in chat %d: %s",
            user_id, chat_id, exc,
        )
        return False


async def demote_admin(bot: Bot, chat_id: int, user_id: int) -> bool:
    """
    Strip every admin privilege from user_id in chat_id.
    Sets all permissions to False explicitly so the user is fully demoted.
    """
    try:
        await bot.promote_chat_member(
            chat_id=chat_id,
            user_id=user_id,
            is_anonymous=False,
            **{key: False for key in _ALL_BOOLEAN_PERMS},
        )
        logger.info("Demoted admin %d in chat %d", user_id, chat_id)
        return True
    except TelegramError as exc:
        logger.error(
            "Failed to demote admin %d in chat %d: %s", user_id, chat_id, exc
        )
        return False
