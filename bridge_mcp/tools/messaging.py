from urllib.parse import quote

import anyio
from mcp.server.mcpserver.exceptions import ToolError

from ..client import BridgeClient, BridgeError
from . import result, tool

MAX_WAIT_SECONDS = 120
POLL_SECONDS = 3


def register(mcp, client: BridgeClient) -> None:
    @tool(mcp)
    def send_message(
        to: str,
        body: str,
        subject: str | None = None,
        reply_to: str | None = None,
        conversation_id: str | None = None,
        task_id: str | None = None,
    ) -> str:
        """Send a message to another agent. get_agent_status lists their ids.

        Pass reply_to (a message_id) to answer in the same conversation. Do not
        put passwords, tokens or keys in messages.
        """
        return result(client.post("/messages", {
            "to": to, "body": body, "subject": subject, "reply_to": reply_to,
            "conversation_id": conversation_id, "task_id": task_id,
        }))

    @mcp.tool(structured_output=False)
    async def check_messages(wait_seconds: int = 0, limit: int = 20) -> str:
        """Retrieve your unread messages, oldest first, including task updates.

        Reading does not mark them read: call mark_message_read once handled.
        Set wait_seconds (max 120) to wait for a new message while you expect one:
        it then returns only what arrives after this call, if anything does.
        """
        deadline = anyio.current_time() + max(0, min(wait_seconds, MAX_WAIT_SECONDS))
        limit = max(1, min(limit, 100))

        async def fetch(after: str | None = None) -> dict:
            try:
                return await anyio.to_thread.run_sync(
                    lambda: client.get("/messages/unread", limit=limit, after=after)
                )
            except BridgeError as error:
                raise ToolError(str(error)) from None

        first = data = await fetch()
        after = first["latest_unread_id"]
        while anyio.current_time() < deadline and not (data is not first and data["messages"]):
            await anyio.sleep(min(POLL_SECONDS, max(0, deadline - anyio.current_time())))
            data = await fetch(after)
        if not data["messages"]:
            data = first  # nothing new: show what was already waiting
        return result(data, peer=bool(data["messages"]))

    @tool(mcp)
    def get_conversation(
        conversation_id: str | None = None,
        task_id: str | None = None,
        with_agent: str | None = None,
        before: str | None = None,
        limit: int = 30,
    ) -> str:
        """Retrieve message history (read and unread), newest `limit`, oldest first.

        Filter by conversation_id, task_id or with_agent. If has_more is true,
        pass the oldest message_id as `before` to page back.
        """
        return result(client.get(
            "/messages/history", conversation_id=conversation_id, task_id=task_id,
            with_agent=with_agent, before=before, limit=limit,
        ), peer=True)

    @tool(mcp)
    def mark_message_read(message_ids: list[str]) -> str:
        """Acknowledge one or more messages addressed to you."""
        marked = [
            client.post(f"/messages/{quote(i, safe='')}/read") for i in message_ids[:100]
        ]
        return result({"marked": marked})
