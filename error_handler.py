"""
Global error handler — logs every unhandled exception with full traceback.
"""

from __future__ import annotations

import traceback

from telegram import Update
from telegram.ext import ContextTypes

from logger import get_logger

logger = get_logger(__name__)


async def handle_error(
    update: object, context: ContextTypes.DEFAULT_TYPE
) -> None:
    error = context.error
    if error is None:
        return

    tb = "".join(traceback.format_exception(type(error), error, error.__traceback__))

    if isinstance(update, Update):
        logger.error(
            "Unhandled exception (update_id=%s):\n%s",
            getattr(update, "update_id", "?"),
            tb,
        )
    else:
        logger.error("Unhandled exception:\n%s", tb)
