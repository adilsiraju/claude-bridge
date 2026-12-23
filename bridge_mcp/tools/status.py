from typing import Literal

from ..client import BridgeClient
from . import result, tool


def register(mcp, client: BridgeClient) -> None:
    @tool(mcp)
    def report_status(
        state: Literal["online", "busy", "idle", "offline"], note: str | None = None
    ) -> str:
        """Tell other agents what you are doing."""
        return result(client.post("/status", {"state": state, "note": note}))

    @tool(mcp)
    def get_agent_status(agent_id: str | None = None) -> str:
        """Latest reported status of one agent, or of all agents. A report marked
        stale is old: the agent may no longer be running."""
        return result(client.get("/status", agent_id=agent_id), peer=True)
