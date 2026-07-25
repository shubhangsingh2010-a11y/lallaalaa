"""
Background polling monitor — reliable enforcement fallback.

Why this exists
---------------
Telegram channels do NOT reliably deliver chat_member updates. This
monitor polls every POLL_INTERVAL seconds and is the primary enforcement
path for tracked join requests.

How it works
------------
For every pending join request stored in the DB:
  1. Call getChatMember to check if the user is now a full member.
     → If yes: the request was APPROVED → demote all bot-promoted admins.
  2. If still LEFT and the request is older than DISMISS_GRACE_SECONDS:
     → Call declineChatJoinRequest as a probe.
       • BadRequest (request already gone): an admin DISMISSED it
         → demote all bot-promoted admins.
       • Success: request was still pending; bot cleaned it up
         → no demotion (bot action, not admin action).

Why the grace period
--------------------
declineChatJoinRequest succeeds on still-pending requests, so we wait
DISMISS_GRACE_SECONDS before probing. This ensures the approval path
(getChatMember → MEMBER) has had several sweeps to fire first, and avoids
race conditions where we probe a brand-new request before any admin has
had a chance to act.

Deduplication
-------------
consume_join_request() is an atomic SQL DELETE. Both this monitor and
the chat_member update handler call it; whichever fires first gets True
and performs the demotion — the other silently skips.

Task lifecycle
--------------
The task reference is kept in a module-level set to prevent Python's GC
from silently discarding it between sweeps.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from telegram import Bot
from telegram.constants import ChatMemberStatus
from telegram.error import BadRequest, TelegramError

import database
from logger import get_logger
from services.enforcement import demote_all_bot_admins
from services.request_tracker import request_tracker

logger = get_logger(__name__)

POLL_INTERVAL = 5           # seconds between full sweeps
DISMISS_GRACE_SECONDS = 30  # minimum age before probing for dismissal

# ── Task registry (prevents GC) ───────────────────────────────────────
_tasks: set[asyncio.Task] = set()


def start(bot: Bot) -> asyncio.Task:
    """
    Create and register the monitor task.  Call once from post_init.
    Returns the Task so the caller can also hold a reference if desired.
    """
    task = asyncio.create_task(_run(bot), name="join-request-monitor")
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return task


# ── Main loop ─────────────────────────────────────────────────────────

async def _run(bot: Bot) -> None:
    logger.info("Join-request monitor started (polling every %ds).", POLL_INTERVAL)
    sweep_n = 0
    while True:
        await asyncio.sleep(POLL_INTERVAL)
        sweep_n += 1
        try:
            hits = await _sweep(bot)
            # Log a heartbeat every 60 s so we can confirm it's alive
            if sweep_n % (60 // POLL_INTERVAL) == 0:
                pending_total = sum(
                    len(v) for v in (await database.get_all_join_requests()).values()
                )
                logger.info(
                    "Monitor heartbeat — sweep #%d | pending tracked requests: %d",
                    sweep_n, pending_total,
                )
            if hits:
                logger.info("Monitor sweep #%d — acted on %d event(s).", sweep_n, hits)
        except asyncio.CancelledError:
            logger.info("Monitor task cancelled.")
            raise
        except Exception as exc:
            logger.error("Monitor sweep #%d error: %s", sweep_n, exc, exc_info=True)


# ── Sweep ─────────────────────────────────────────────────────────────

async def _sweep(bot: Bot) -> int:
    """
    Check every persisted pending join request.
    Returns the number of enforcement actions taken this sweep.
    """
    pending = await database.get_all_join_requests_with_timestamps()
    if not pending:
        return 0

    hits = 0
    for chat_id, user_map in pending.items():
        for user_id, created_at_iso in user_map.items():
            if await _check_one(bot, chat_id, user_id, created_at_iso):
                hits += 1
    return hits


# ── Helpers ───────────────────────────────────────────────────────────

def _parse_age_seconds(created_at_iso: str) -> float:
    """Return how many seconds ago created_at_iso was, or 0 on parse error."""
    if not created_at_iso:
        return 0.0
    try:
        # SQLite stores CURRENT_TIMESTAMP as "YYYY-MM-DD HH:MM:SS" (UTC)
        dt = datetime.strptime(created_at_iso, "%Y-%m-%d %H:%M:%S").replace(
            tzinfo=timezone.utc
        )
        return (datetime.now(timezone.utc) - dt).total_seconds()
    except ValueError:
        return 0.0


# ── Per-request check ─────────────────────────────────────────────────

async def _check_one(
    bot: Bot, chat_id: int, user_id: int, created_at_iso: str
) -> bool:
    """
    Check a single tracked user.
    Returns True if an enforcement action (approval or dismissal) was taken.
    """
    try:
        member = await bot.get_chat_member(chat_id, user_id)
    except TelegramError as exc:
        err = str(exc).lower()
        # If the user/chat is gone entirely, clean up the stale record.
        if any(k in err for k in ("user not found", "chat not found",
                                   "bot was kicked", "deactivated",
                                   "invalid user", "user_not_participant")):
            request_tracker.consume(chat_id, user_id)
            await database.remove_join_request(chat_id, user_id)
            logger.debug(
                "Removed stale join-request record: chat=%d user=%d (%s)",
                chat_id, user_id, exc,
            )
        # All other errors (network, rate-limit) — skip this cycle.
        return False

    # ── Path A: user became a member → join request was APPROVED ──────
    if member.status in (
        ChatMemberStatus.MEMBER,
        ChatMemberStatus.ADMINISTRATOR,
        ChatMemberStatus.OWNER,
    ):
        # Atomic claim: returns True only if this sweep is the first to notice.
        was_pending = await database.consume_join_request(chat_id, user_id)
        if not was_pending:
            # Already handled by the chat_member update handler.
            request_tracker.consume(chat_id, user_id)   # keep tracker in sync
            return False

        request_tracker.consume(chat_id, user_id)

        approved_name = (
            f"@{member.user.username}" if member.user.username
            else member.user.full_name
        )

        logger.warning(
            "MONITOR — join request approved: '%s' (%d) is now MEMBER in chat %d. "
            "Demoting all bot-promoted admins.",
            approved_name, user_id, chat_id,
        )

        await demote_all_bot_admins(
            bot, chat_id,
            triggered_by=f"join request approved for {approved_name} (detected by polling monitor)",
        )
        return True

    # ── Path B: user is still LEFT → may be pending OR dismissed ──────
    #
    # Telegram does NOT send a chat_member update when an admin dismisses a
    # join request in a channel (no membership status change occurs).
    # We detect dismissals by probing declineChatJoinRequest:
    #   • Success   → request was still pending; bot just cleaned it up.
    #                 No admin action → no demotion.
    #   • BadRequest → request no longer exists; since the user is not a
    #                 member, an admin must have dismissed it → DEMOTE.
    #
    # We wait DISMISS_GRACE_SECONDS before probing so the approval path
    # has time to run first and to avoid racing brand-new requests.

    age = _parse_age_seconds(created_at_iso)
    if age < DISMISS_GRACE_SECONDS:
        return False   # Too recent — wait for grace period to elapse

    try:
        await bot.decline_chat_join_request(chat_id, user_id)

        # ── Success: request was still pending; bot declined it ───────
        # This is a bot action (not an admin action), so no demotion.
        request_tracker.consume(chat_id, user_id)
        await database.remove_join_request(chat_id, user_id)
        logger.debug(
            "MONITOR — auto-declined stale pending request: "
            "chat=%d user=%d (no admin action, no demotion).",
            chat_id, user_id,
        )
        return False

    except BadRequest as exc:
        err = str(exc).lower()

        if "user_already_participant" in err or "already a member" in err:
            # Race condition: user was approved between getChatMember and here.
            # The approval path will clean this up on the next sweep.
            return False

        # Any other BadRequest means the request no longer exists.
        # Since the user is LEFT (not a member), an admin dismissed it.
        was_pending = await database.consume_join_request(chat_id, user_id)
        request_tracker.consume(chat_id, user_id)

        if not was_pending:
            # Already claimed by another code path.
            return False

        logger.warning(
            "MONITOR — join request dismissed by admin: "
            "chat=%d user=%d (error: %s). Demoting all bot-promoted admins.",
            chat_id, user_id, exc,
        )

        await demote_all_bot_admins(
            bot, chat_id,
            triggered_by="join request dismissed by an admin (detected by polling monitor)",
        )
        return True

    except TelegramError as exc:
        # Network / rate-limit errors — skip this cycle.
        logger.debug(
            "MONITOR — could not probe dismissal for chat=%d user=%d: %s",
            chat_id, user_id, exc,
        )
        return False
