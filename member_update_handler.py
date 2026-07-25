"""
Chat Member Update Handler — real-time enforcement.

Fires when Telegram delivers a chat_member update showing a status change
for any user in a managed channel.

Decision tree
-------------
A) new status == MEMBER  (join request APPROVED)
   1. Not a managed channel → skip.
   2. Approver is the bot itself → clean up tracker, skip.
   3. Approver is a bot-promoted admin → demote them immediately.
      Covers BOTH tracked and pre-existing (untracked) requests.
   4. Approver is NOT a bot-promoted admin (owner / anonymous entity):
      • Joining user was tracked → demote ALL bot-promoted admins.
      • Not tracked → likely a legitimate direct-add by owner; ignore.

B) new status == LEFT / KICKED / BANNED  (join request DISMISSED)
   Only act if the affected user had a TRACKED pending join request —
   otherwise this is just a normal member leaving or being kicked.
   1. Not a managed channel → skip.
   2. User was NOT tracked → ignore (ordinary leave / kick).
   3. User WAS tracked (= admin dismissed a pending join request):
      • Dismisser is a bot-promoted admin → demote them immediately.
      • Dismisser is NOT a bot-promoted admin (owner / anonymous):
        → demote ALL bot-promoted admins.

The polling monitor (services/monitor.py) is the primary reliable path for
APPROVALS. Dismissals are only detectable via this real-time update handler
because getChatMember cannot distinguish "still pending" from "dismissed"
(both show as LEFT), so the monitor cannot handle them.
"""

from __future__ import annotations

from telegram import Bot, Update
from telegram.constants import ChatMemberStatus
from telegram.ext import ContextTypes

import database
from logger import get_logger
from services.admin_manager import demote_admin
from services.enforcement import demote_all_bot_admins
from services.request_tracker import request_tracker

logger = get_logger(__name__)

# Statuses that indicate a join request was dismissed / user left.
# Note: python-telegram-bot uses BANNED for what Telegram calls "kicked".
# There is no separate KICKED attribute in ChatMemberStatus.
_DISMISS_STATUSES = frozenset({
    ChatMemberStatus.LEFT,
    ChatMemberStatus.BANNED,
})


async def handle_member_update(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    evt = update.chat_member
    if evt is None:
        return

    new_member     = evt.new_chat_member
    affected_user  = new_member.user
    acting_user    = evt.from_user   # the admin who approved / dismissed
    chat           = evt.chat
    chat_title     = chat.title or str(chat.id)
    new_status     = new_member.status

    if new_status == ChatMemberStatus.MEMBER:
        await _handle_approval(context, evt, affected_user, acting_user, chat, chat_title)
    elif new_status in _DISMISS_STATUSES:
        await _handle_dismissal(context, evt, affected_user, acting_user, chat, chat_title)
    # All other transitions (ADMINISTRATOR, OWNER, RESTRICTED) — not relevant here.


# ── Path A: join request approved (user became MEMBER) ────────────────

async def _handle_approval(
    context, evt, affected_user, acting_user, chat, chat_title
) -> None:
    actor_display = _display(acting_user)

    logger.info(
        "chat_member → MEMBER | chat='%s'(%d) | user='%s'(%d) | "
        "approved_by='%s'(%d)",
        chat_title, chat.id,
        affected_user.full_name, affected_user.id,
        actor_display, acting_user.id,
    )

    # ── Only act on channels we manage ───────────────────────────────
    owner_id = await database.get_channel_owner(chat.id)
    if owner_id is None:
        return

    # ── Case 1: bot approved this itself ─────────────────────────────
    if acting_user.id == context.bot.id:
        request_tracker.consume(chat.id, affected_user.id)
        await database.remove_join_request(chat.id, affected_user.id)
        logger.debug(
            "Bot itself approved user %d in chat %d — skipping.",
            affected_user.id, chat.id,
        )
        return

    # ── Case 2: approver is a bot-promoted admin ──────────────────────
    actor_is_bot_admin = await database.is_bot_promoted(chat.id, acting_user.id)

    if actor_is_bot_admin:
        request_tracker.consume(chat.id, affected_user.id)
        await database.consume_join_request(chat.id, affected_user.id)

        logger.warning(
            "VIOLATION (approval) — bot-promoted admin '%s'(%d) approved "
            "'%s'(%d) in '%s'(%d). Demoting immediately.",
            actor_display, acting_user.id,
            affected_user.full_name, affected_user.id,
            chat_title, chat.id,
        )

        await _demote_single(
            context.bot, chat.id, acting_user.id, actor_display,
            chat_title, owner_id,
            action="approved a join request",
            affected_name=affected_user.full_name,
        )
        return

    # ── Case 3: approver is NOT a bot-promoted admin ──────────────────
    was_tracked = request_tracker.consume(chat.id, affected_user.id)
    if not was_tracked:
        was_tracked = await database.consume_join_request(chat.id, affected_user.id)

    if was_tracked:
        logger.warning(
            "VIOLATION (approval) — tracked join request for '%s'(%d) approved "
            "by unidentifiable actor '%s'(%d) in '%s'(%d). Demoting all bot-admins.",
            affected_user.full_name, affected_user.id,
            actor_display, acting_user.id,
            chat_title, chat.id,
        )
        await demote_all_bot_admins(
            context.bot, chat.id,
            triggered_by=(
                f"{actor_display} approved {affected_user.full_name} "
                f"(approver identity could not be confirmed)"
            ),
        )
    else:
        # Untracked join and approver is not our admin — probably owner
        # adding a trusted person directly. Ignore.
        logger.debug(
            "Untracked member join by non-bot-admin '%s'(%d) in '%s'(%d) — ignored.",
            actor_display, acting_user.id, chat_title, chat.id,
        )


# ── Path B: join request dismissed (user left / was kicked) ───────────

async def _handle_dismissal(
    context, evt, affected_user, acting_user, chat, chat_title
) -> None:
    # Only care about this if the user had a tracked pending join request.
    # (A normal member leaving or being kicked will NOT be in the tracker.)
    was_tracked = request_tracker.consume(chat.id, affected_user.id)
    if not was_tracked:
        was_tracked = await database.consume_join_request(chat.id, affected_user.id)

    if not was_tracked:
        # Not a dismiss of a pending join request — ordinary leave / kick.
        return

    # ── Only act on channels we manage ───────────────────────────────
    owner_id = await database.get_channel_owner(chat.id)
    if owner_id is None:
        return

    # acting_user can be None for anonymous channel admin actions.
    actor_display = _display(acting_user) if acting_user is not None else "unknown admin"

    logger.info(
        "chat_member → %s | chat='%s'(%d) | user='%s'(%d) | "
        "dismissed_by='%s'(%d)",
        evt.new_chat_member.status.upper(),
        chat_title, chat.id,
        affected_user.full_name, affected_user.id,
        actor_display, acting_user.id,
    )

    # ── Hard rule: ANY dismissed tracked request → demote ALL admins ──
    # It doesn't matter who dismissed — any interaction with a pending
    # join request (approval OR dismissal) is a violation.
    logger.warning(
        "VIOLATION (dismiss) — tracked join request for '%s'(%d) dismissed "
        "by '%s'(%d) in '%s'(%d). Demoting ALL bot-promoted admins immediately.",
        affected_user.full_name, affected_user.id,
        actor_display, acting_user.id,
        chat_title, chat.id,
    )
    await demote_all_bot_admins(
        context.bot, chat.id,
        triggered_by=(
            f"{actor_display} dismissed the join request for "
            f"{affected_user.full_name}"
        ),
    )


# ── Shared helpers ────────────────────────────────────────────────────

def _display(user) -> str:
    return f"@{user.username}" if user.username else user.full_name


async def _demote_single(
    bot: Bot,
    chat_id: int,
    user_id: int,
    actor_display: str,
    chat_title: str,
    owner_id: int,
    *,
    action: str,
    affected_name: str,
) -> None:
    """Demote one bot-promoted admin and notify the channel owner."""
    success = await demote_admin(bot, chat_id, user_id)

    if success:
        logger.warning(
            "DEMOTED '%s'(%d) in '%s'(%d).",
            actor_display, user_id, chat_title, chat_id,
        )
        await database.remove_promoted_admin(chat_id, user_id)
        msg = (
            f"🚨 <b>Admin demoted automatically</b>\n\n"
            f"📢 Channel: <b>{chat_title}</b>\n"
            f"👤 Admin: <b>{actor_display}</b>\n\n"
            f"They {action} for <b>{affected_name}</b> "
            f"and were immediately demoted."
        )
    else:
        logger.error(
            "FAILED to demote '%s'(%d) in '%s'(%d).",
            actor_display, user_id, chat_title, chat_id,
        )
        msg = (
            f"⚠️ <b>Demotion failed</b>\n\n"
            f"📢 Channel: <b>{chat_title}</b>\n"
            f"👤 <b>{actor_display}</b> {action} for "
            f"<b>{affected_name}</b>, but the bot could not demote them.\n\n"
            f"Please demote them manually and verify the bot has "
            f"<b>Add New Admins</b> permission."
        )

    try:
        await bot.send_message(owner_id, msg, parse_mode="HTML")
    except Exception as exc:
        logger.warning("Could not DM owner %d: %s", owner_id, exc)
