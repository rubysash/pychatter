# history.py
"""Message history for the input box. Pure: no GUI access."""


class MessageHistory:
    """Sent messages, with a cursor for Up/Down recall."""

    def __init__(self) -> None:
        self._items: list[str] = []
        self._index = 0

    def __len__(self) -> int:
        return len(self._items)

    def add(self, text: str) -> None:
        self._items.append(text)
        self._index = len(self._items)  # next recall starts from the newest

    def previous(self) -> str | None:
        """Step back one message; None when there is no history."""
        if not self._items:
            return None
        self._index = max(0, self._index - 1)
        return self._items[self._index]

    def next(self) -> str:
        """Step forward one message; "" once past the newest."""
        self._index = min(len(self._items), self._index + 1)
        if self._index < len(self._items):
            return self._items[self._index]
        return ""
