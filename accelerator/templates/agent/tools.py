"""Tool handlers for this agent. Each function takes the tool's input fields as keyword arguments
and returns a string or a JSON-serializable value. Raise an exception to report an error to the model."""

from datetime import datetime, timezone


def get_current_time() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
