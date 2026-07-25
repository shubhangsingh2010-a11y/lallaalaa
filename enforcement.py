"""
Shared enforcement logic — demote all bot-promoted admins in a channel
and notify the owner via DM.

Centralised here so both the chat_member update handler and the
background polling monitor share exactly the same demotion path.
"""

from __future__ import annotations

from telegram import Bot

import database
from logger import get_logger
from services.admin_manager import demote_admin

logger = get_logger(__name__)


async def demote_all_bot_admins(
    bot: Bot,
    chat_id: int,
    triggered_by: str = "",
) -> None:
    """
    Demote every admin the bot has promoted in *chat_id* and notify
    the channel owner.

    triggered_by: short human-readable context string for the DM
                  notification (e.g. who approved which user).
    """
    admins = await database.get_promoted_admins(chat_id)
    if not admins:
        logger.info("No bot-promoted admins to demote in chat %d.", chat_id)
        return

    try:
        chat       = await bot.get_chat(chat_id)
        chat_title = chat.title or str(chat_id)
    except Exception:
        chat_title = str(chat_id)

    demoted: list[str] = []
    failed:  list[str] = []

    for admin in admins:
        admin_id      = admin["user_id"]
        admin_display = admin.get("display_name") or str(admin_id)

        success = await demote_admin(bot, chat_id, admin_id)
        if success:
            logger.warning(
                "DEMOTED '%s' (%d) in '%s' (%d). Trigger: %s",
                admin_display, admin_id, chat_title, chat_id, triggered_by,
            )
            await database.remove_promoted_admin(chat_id, admin_id)
            demoted.append(admin_display)
        else:
            logger.error(
                "FAILED to demote '%s' (%d) in '%s' (%d).",
                admin_display, admin_id, chat_title, chat_id,
            )
            failed.append(admin_display)

    owner_id = await database.get_channel_owner(chat_id)
    if not owner_id:
        return

    demoted_str = "<b>" + ", ".join(demoted) + "</b>" if demoted else "none"

    msg = (
        f"🚨 <b>Admin(s) demoted automatically</b>\n\n"
        f"📢 Channel: <b>{chat_title}</b>\n"
    )
    if triggered_by:
        msg += f"⚡ Trigger: {triggered_by}\n"
    msg += f"\n✅ Demoted: {demoted_str}"
    if failed:
        msg += (
            f"\n❌ Could not demote: {', '.join(failed)}\n"
            "Please remove them manually — the bot may lack permission."
        )

    try:
        await bot.send_message(owner_id, msg, parse_mode="HTML")
    except Exception as exc:
        logger.warning("Could not DM owner %d: %s", owner_id, exc)
