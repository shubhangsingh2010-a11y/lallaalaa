"""
Permission constants and helpers.

PERMISSIONS is an ordered dict: perm_key → human label.
The keys match the keyword arguments accepted by bot.promote_chat_member().
"""

from __future__ import annotations

from telegram import ChatMemberAdministrator

# All permissions the bot needs and can grant — ordered for display
PERMISSIONS: dict[str, str] = {
    "can_manage_chat":        "Manage Chat",
    "can_post_messages":      "Post Messages",
    "can_edit_messages":      "Edit Messages",
    "can_delete_messages":    "Delete Messages",
    "can_manage_video_chats": "Manage Video Chats",
    "can_restrict_members":   "Ban & Restrict Members",
    "can_promote_members":    "Add New Admins",
    "can_change_info":        "Change Channel Info",
    "can_invite_users":       "Invite Users via Link",
    "can_pin_messages":       "Pin Messages",
    "can_post_stories":       "Post Stories",
    "can_edit_stories":       "Edit Stories",
    "can_delete_stories":     "Delete Stories",
    "is_anonymous":           "Anonymous Admin",
}

ALL_PERM_KEYS: list[str] = list(PERMISSIONS.keys())


# ──────────────────────────────────────────────
# Bot permission checking
# ──────────────────────────────────────────────

def check_bot_permissions(member: ChatMemberAdministrator) -> dict[str, bool]:
    """Map each perm key to True/False based on the bot's current admin status."""
    return {key: bool(getattr(member, key, False)) for key in ALL_PERM_KEYS}


def format_permission_report(status: dict[str, bool]) -> str:
    lines = []
    for key, label in PERMISSIONS.items():
        icon = "✅" if status.get(key) else "❌"
        lines.append(f"{icon} {label}")
    return "\n".join(lines)


def all_granted(status: dict[str, bool]) -> bool:
    return all(status.values())


def missing_labels(status: dict[str, bool]) -> list[str]:
    return [PERMISSIONS[k] for k, v in status.items() if not v]


# ──────────────────────────────────────────────
# URL helper — bot admin invite link
# ──────────────────────────────────────────────

def build_add_url(bot_username: str) -> str:
    """Return the Telegram URL that opens the channel-selection screen
    with admin permissions pre-ticked.

    Note: 'anonymous' is intentionally excluded — only channel owners can
    grant that right, so including it causes a 'Forbidden Rights' error
    when a non-owner admin (with Add New Admins permission) tries to use
    the button.
    """
    params = "+".join([
        "change_info", "post_messages", "edit_messages", "delete_messages",
        "invite_users", "restrict_members", "pin_messages", "promote_members",
        "manage_video_chats", "manage_chat",
        "post_stories", "edit_stories", "delete_stories",
    ])
    return f"https://t.me/{bot_username}?startchannel&admin={params}"
