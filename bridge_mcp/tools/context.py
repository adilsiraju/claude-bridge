from ..client import BridgeClient
from . import result, tool


def register(mcp, client: BridgeClient) -> None:
    @tool(mcp)
    def share_context(
        title: str,
        content: str,
        tags: list[str] | None = None,
        audience: str | None = None,
        task_id: str | None = None,
    ) -> str:
        """Store a finding, summary or note that other agents can look up later.

        Visible to every agent unless `audience` names one; with a task_id it defaults
        to the other participant of that task. Never include secrets.
        """
        return result(client.post("/context", {
            "title": title, "content": content, "tags": tags or [],
            "audience": audience, "task_id": task_id,
        }))

    @tool(mcp)
    def get_shared_context(
        context_id: str | None = None,
        query: str | None = None,
        tag: str | None = None,
        task_id: str | None = None,
        author: str | None = None,
        limit: int = 10,
    ) -> str:
        """Search shared context, newest first. Lists show a preview of long
        entries; pass context_id to read one in full."""
        return result(client.get(
            "/context", context_id=context_id, query=query, tag=tag,
            task_id=task_id, author=author, limit=limit,
        ), peer=True)
