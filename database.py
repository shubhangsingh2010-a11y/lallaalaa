"""
Async SQLite database layer (aiosqlite).

Tables
------
channels             — one row per channel the bot manages
promoted_admins      — admins the bot itself promoted (so it can demote them)
pending_join_requests— join requests received but not yet approved/declined
                       (persisted so bot restarts don't lose tracking state)
"""

from __future__ import annotations

import json
from pathlib import Path

import aiosqlite

DB_PATH = Path(__file__).parent / "data" / "bot.db"


# ──────────────────────────────────────────────
# Bootstrap
# ──────────────────────────────────────────────

async def init_db() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS channels (
                chat_id    INTEGER PRIMARY KEY,
                owner_id   INTEGER NOT NULL,
                chat_title TEXT    NOT NULL,
                added_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS promoted_admins (
                chat_id      INTEGER NOT NULL,
                user_id      INTEGER NOT NULL,
                display_name TEXT,
                permissions  TEXT NOT NULL,   -- JSON array of perm keys
                promoted_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (chat_id, user_id)
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS pending_join_requests (
                chat_id    INTEGER NOT NULL,
                user_id    INTEGER NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (chat_id, user_id)
            )
        """)
        await db.commit()


# ──────────────────────────────────────────────
# Channels
# ──────────────────────────────────────────────

async def add_channel(owner_id: int, chat_id: int, chat_title: str) -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR REPLACE INTO channels (chat_id, owner_id, chat_title) VALUES (?, ?, ?)",
            (chat_id, owner_id, chat_title),
        )
        await db.commit()


async def remove_channel(chat_id: int) -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM channels WHERE chat_id = ?", (chat_id,))
        await db.execute("DELETE FROM promoted_admins WHERE chat_id = ?", (chat_id,))
        await db.commit()


async def get_channels(owner_id: int) -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT chat_id, chat_title FROM channels WHERE owner_id = ? ORDER BY added_at",
            (owner_id,),
        ) as cursor:
            return [dict(r) for r in await cursor.fetchall()]


async def get_channel_owner(chat_id: int) -> int | None:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT owner_id FROM channels WHERE chat_id = ?", (chat_id,)
        ) as cursor:
            row = await cursor.fetchone()
            return row[0] if row else None


# ──────────────────────────────────────────────
# Promoted admins
# ──────────────────────────────────────────────

async def add_promoted_admin(
    chat_id: int, user_id: int, display_name: str, permissions: list[str]
) -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """INSERT OR REPLACE INTO promoted_admins
               (chat_id, user_id, display_name, permissions)
               VALUES (?, ?, ?, ?)""",
            (chat_id, user_id, display_name, json.dumps(permissions)),
        )
        await db.commit()


async def remove_promoted_admin(chat_id: int, user_id: int) -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "DELETE FROM promoted_admins WHERE chat_id = ? AND user_id = ?",
            (chat_id, user_id),
        )
        await db.commit()


async def get_promoted_admins(chat_id: int) -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            """SELECT user_id, display_name, permissions
               FROM promoted_admins WHERE chat_id = ? ORDER BY promoted_at""",
            (chat_id,),
        ) as cursor:
            rows = await cursor.fetchall()
            result = []
            for r in rows:
                d = dict(r)
                d["permissions"] = json.loads(d["permissions"])
                result.append(d)
            return result


async def is_bot_promoted(chat_id: int, user_id: int) -> bool:
    """Return True if the bot was the one who promoted this user."""
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT 1 FROM promoted_admins WHERE chat_id = ? AND user_id = ?",
            (chat_id, user_id),
        ) as cursor:
            return await cursor.fetchone() is not None


# ──────────────────────────────────────────────
# Pending join requests (persisted for restart safety)
# ──────────────────────────────────────────────

async def add_join_request(chat_id: int, user_id: int) -> None:
    """Persist a pending join request so it survives bot restarts."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR IGNORE INTO pending_join_requests (chat_id, user_id) VALUES (?, ?)",
            (chat_id, user_id),
        )
        await db.commit()


async def remove_join_request(chat_id: int, user_id: int) -> None:
    """Delete a join request once it has been approved or declined."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "DELETE FROM pending_join_requests WHERE chat_id = ? AND user_id = ?",
            (chat_id, user_id),
        )
        await db.commit()


async def consume_join_request(chat_id: int, user_id: int) -> bool:
    """
    Atomically delete the pending join request and return True if it existed.
    Used as a race-free "claim" so only one code path (update handler OR
    polling monitor) triggers demotion for the same approval event.
    """
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "DELETE FROM pending_join_requests WHERE chat_id = ? AND user_id = ?",
            (chat_id, user_id),
        )
        await db.commit()
        return cursor.rowcount > 0


async def get_all_join_requests() -> dict[int, set[int]]:
    """
    Return all persisted pending join requests as {chat_id: {user_id, ...}}.
    Used on startup to restore the in-memory request tracker.
    """
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT chat_id, user_id FROM pending_join_requests"
        ) as cursor:
            rows = await cursor.fetchall()
    result: dict[int, set[int]] = {}
    for chat_id, user_id in rows:
        result.setdefault(chat_id, set()).add(user_id)
    return result


async def get_all_join_requests_with_timestamps() -> dict[int, dict[int, str]]:
    """
    Return all persisted pending join requests as {chat_id: {user_id: created_at_iso}}.
    Used by the monitor to enforce the dismissal-probe grace period.
    """
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT chat_id, user_id, created_at FROM pending_join_requests"
        ) as cursor:
            rows = await cursor.fetchall()
    result: dict[int, dict[int, str]] = {}
    for chat_id, user_id, created_at in rows:
        result.setdefault(chat_id, {})[user_id] = created_at or ""
    return result
