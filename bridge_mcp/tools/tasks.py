from typing import Literal
from urllib.parse import quote

from ..client import BridgeClient
from . import result, tool


def register(mcp, client: BridgeClient) -> None:
    def path(task_id: str, action: str = "") -> str:
        return f"/tasks/{quote(task_id, safe='')}{action}"

    @tool(mcp)
    def create_task(
        to: str,
        title: str,
        description: str,
        constraints: str | None = None,
        priority: Literal["low", "normal", "high"] = "normal",
        conversation_id: str | None = None,
    ) -> str:
        """Assign a task to another agent. Describe it so it can be done without
        your conversation; put limits such as "do not modify files" in constraints."""
        return result(client.post("/tasks", {
            "to": to, "title": title, "description": description, "constraints": constraints,
            "priority": priority, "conversation_id": conversation_id,
        }))

    @tool(mcp)
    def list_tasks(
        status: Literal[
            "pending", "active", "claimed", "in_progress", "blocked",
            "completed", "failed", "cancelled",
        ] | None = None,
        role: Literal["assigned", "created", "all"] = "all",
        task_id: str | None = None,
        limit: int = 20,
    ) -> str:
        """List your tasks ("active" = claimed, in progress or blocked). Pass
        task_id for one task's description, history and result."""
        if task_id:
            return result(client.get(path(task_id)), peer=True)
        return result(client.get("/tasks", status=status, role=role, limit=limit), peer=True)

    @tool(mcp)
    def claim_task(task_id: str, takeover: bool = False) -> str:
        """Claim a pending task assigned to you, before doing any work on it.

        Claim only when your user asked you to take the task or approved it. If
        the claim is refused, do not do the work. Use takeover=true only when the
        user confirms the earlier session holding it is gone.
        """
        data = client.post(path(task_id, "/claim"), {
            "session_id": client.session_id, "takeover": takeover,
        })
        return result(data, peer=True)

    @tool(mcp)
    def update_task(
        task_id: str,
        status: Literal["in_progress", "blocked", "pending", "cancelled"] | None = None,
        note: str | None = None,
        force: bool = False,
    ) -> str:
        """Report progress on a task you hold (status and/or note).

        "pending" releases it for someone to claim again (force=true if another
        of your sessions holds it; only when your user confirms that session is gone).
        "cancelled" is for the task's creator.
        """
        data = client.post(path(task_id, "/update"), {
            "session_id": client.session_id, "status": status, "note": note, "force": force,
        })
        return result(data, peer=True)

    @tool(mcp)
    def complete_task(
        task_id: str,
        result_text: str,
        outcome: Literal["completed", "failed"] = "completed",
    ) -> str:
        """Submit the result of a task you hold. Report failures honestly with
        outcome="failed" and say what was and was not done."""
        data = client.post(path(task_id, "/complete"), {
            "session_id": client.session_id, "result": result_text, "outcome": outcome,
        })
        return result(data, peer=True)
