"""
In-memory store for pending join requests.

Lifecycle:
  1. A user submits a join request  →  add(chat_id, user_id)
  2. The request is approved        →  consume(chat_id, user_id) returns True
  3. The request is declined/revoked→  remove(chat_id, user_id)

Thread-safety is guaranteed by a Lock so asyncio tasks and any
future threads can share the same singleton safely.
"""

from __future__ import annotations

import threading
from collections import defaultdict

from logger import get_logger

logger = get_logger(__name__)


class RequestTracker:
    """Tracks which users have a pending join request per chat."""

    def __init__(self) -> None:
        # { chat_id: {user_id, ...} }
        self._pending: dict[int, set[int]] = defaultdict(set)
        self._lock = threading.Lock()

    # ------------------------------------------------------------------
    # Mutations
    # ------------------------------------------------------------------

    def add(self, chat_id: int, user_id: int) -> None:
        """Record a new pending join request."""
        with self._lock:
            self._pending[chat_id].add(user_id)
        logger.debug("Tracked pending request: chat=%d user=%d", chat_id, user_id)

    def remove(self, chat_id: int, user_id: int) -> None:
        """Remove a request without checking (e.g. when it is declined)."""
        with self._lock:
            self._pending[chat_id].discard(user_id)
        logger.debug("Removed pending request: chat=%d user=%d", chat_id, user_id)

    def consume(self, chat_id: int, user_id: int) -> bool:
        """
        Atomically check-and-remove.
        Returns True if the user had a tracked pending request, False otherwise.
        """
        with self._lock:
            pending_in_chat = self._pending.get(chat_id, set())
            if user_id in pending_in_chat:
                pending_in_chat.discard(user_id)
                logger.debug(
                    "Consumed pending request: chat=%d user=%d", chat_id, user_id
                )
                return True
        return False

    # ------------------------------------------------------------------
    # Introspection (useful for debugging)
    # ------------------------------------------------------------------

    def pending_count(self, chat_id: int) -> int:
        with self._lock:
            return len(self._pending.get(chat_id, set()))


# Module-level singleton shared across all handlers
request_tracker = RequestTracker()
