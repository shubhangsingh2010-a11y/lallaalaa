"""
Admin demotion service.

Removes every admin privilege from the target user by calling
promoteChatMember with all permission flags set to False.

This approach works for both channel admins and group admins.
The bot itself must hold the `can_promote_members` privilege to demote others.
"""

from __future__ import annotations

from telegram import Bot
from telegram.error import TelegramError

from logger import get_logger

logger = get_logger(__name__)


async def demote_admin(bot: Bot, chat_id: int, user_id: int) -> bool:
    """
    Strip all admin rights from *user_id* in *chat_id*.

    Returns:
        True   – demotion succeeded.
        False  – demotion failed (already logged).

    Note:
        Telegram does not raise an error when demoting a non-admin, so this
        call is safe to issue even if the target was already demoted by the
        time the coroutine runs.
    """
    try:
        await bot.promote_chat_member(
            chat_id=chat_id,
            user_id=user_id,
            # Revoke every promotable privilege
            is_anonymous=False,
            can_manage_chat=False,
            can_post_messages=False,
            can_edit_messages=False,
            can_delete_messages=False,
            can_manage_video_chats=False,
            can_restrict_members=False,
            can_promote_members=False,
            can_change_info=False,
            can_invite_users=False,
            can_pin_messages=False,
            can_post_stories=False,
            can_edit_stories=False,
            can_delete_stories=False,
        )
        logger.info(
            "Demoted admin %d in chat %d — all privileges removed.", user_id, chat_id
        )
        return True

    except TelegramError as exc:
        logger.error(
            "Failed to demote admin %d in chat %d: %s", user_id, chat_id, exc
        )
        return False
