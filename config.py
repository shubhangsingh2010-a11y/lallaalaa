"""
Configuration module — loads required settings from environment variables.
Fails loudly at startup if any required variable is missing.
"""

import os


def _require(key: str) -> str:
    value = os.environ.get(key)
    if not value:
        raise EnvironmentError(
            f"Required environment variable '{key}' is not set. "
            "Make sure it is configured as a Replit Secret."
        )
    return value


BOT_TOKEN: str = _require("BOT_TOKEN")
