from abc import ABC, abstractmethod


class BaseChatConnector(ABC):
    """Pluggable inbound channel (Telegram today; Signal/Matrix/... later)."""

    name: str = "base"

    @abstractmethod
    async def start(self) -> None:
        """Begin receiving messages (spawn background task)."""

    @abstractmethod
    async def stop(self) -> None: ...

    @abstractmethod
    async def send(self, chat_id: str | int, text: str) -> None:
        """Send a plain-text message to a user."""
