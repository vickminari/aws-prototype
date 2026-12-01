from typing import Any


class MemoryQueue:
    """Process-local queue used for development and tests."""

    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []

    def publish(self, message: dict[str, Any]) -> None:
        self.messages.append(dict(message))
