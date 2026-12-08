"""Common base class for every agent in the swarm."""

from __future__ import annotations

from app.world import World


class Agent:
    """An autonomous specialist that observes and acts on the shared world.

    Agents communicate through the world's event log: ``report`` records an
    observation or action, ``tell`` records an explicit agent-to-agent message
    so the collaboration is visible and auditable in the dashboard.
    """

    name: str = "Agent"

    def __init__(self, world: World) -> None:
        self.world = world

    def report(self, kind: str, message: str) -> None:
        self.world.log(self.name, kind, message)

    def tell(self, recipient: str, message: str) -> None:
        self.world.log(self.name, "message", f"→ {recipient}: {message}")
