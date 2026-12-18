"""Upstream WebSocket connection budget.

Dhan allows 5 concurrent WebSocket connections per client id across its feeds; opening a 6th
disconnects the oldest one (code 805). NEXUS hands out named slots and refuses beyond the limit,
reporting the refusal, instead of letting the server silently drop a feed.
"""
from __future__ import annotations


class SocketBudget:
    def __init__(self, limit: int = 5) -> None:
        self.limit = limit
        self._held: set[str] = set()
        self.refused: dict[str, int] = {}

    def acquire(self, name: str) -> bool:
        if name in self._held:
            return True
        if len(self._held) >= self.limit:
            self.refused[name] = self.refused.get(name, 0) + 1
            return False
        self._held.add(name)
        return True

    def release(self, name: str) -> None:
        self._held.discard(name)

    def held(self) -> list[str]:
        return sorted(self._held)

    def status(self) -> dict:
        return {"limit": self.limit, "held": self.held(), "free": self.limit - len(self._held), "refused": dict(self.refused)}
