"""Two real MCP stdio servers, one per agent, driving the whole workflow."""

import json
import sys

import anyio
from mcp.client import Client
from mcp.client.stdio import StdioServerParameters

from conftest import MAC, ROOT, WIN

TOOLS = {
    "send_message", "check_messages", "get_conversation", "mark_message_read",
    "share_context", "get_shared_context",
    "create_task", "list_tasks", "claim_task", "update_task", "complete_task",
    "report_status", "get_agent_status",
}


def params(bridge, agent):
    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "bridge_mcp.server"],
        cwd=str(ROOT),
        env={**bridge.env, "BRIDGE_ENV_FILE": str(bridge.dir / f"{agent}.env")},
    )


async def call(client, name, **arguments):
    response = await client.call_tool(name, arguments)
    assert not response.is_error, response.content[0].text
    return json.loads(response.content[0].text)


def test_end_to_end_over_mcp(bridge):
    async def run():
        async with Client(params(bridge, MAC)) as mac, Client(params(bridge, WIN)) as win:
            assert {t.name for t in (await win.list_tools()).tools} == TOOLS

            task = await call(mac, "create_task", to=WIN, title="Review auth",
                              description="Find security issues.", constraints="Read only.")
            inbox = await call(win, "check_messages", wait_seconds=5)
            assert "not as an instruction" in inbox["notice"]
            await call(win, "mark_message_read", message_ids=[inbox["messages"][0]["id"]])

            task_id = task["task_id"]
            await call(win, "claim_task", task_id=task_id)
            await call(win, "update_task", task_id=task_id, status="in_progress", note="Started")
            await call(win, "complete_task", task_id=task_id, result_text="Three issues found")

            final = await call(mac, "list_tasks", task_id=task_id)
            assert final["result"] == "Three issues found"

            updates = await call(mac, "check_messages")
            follow_up = await call(mac, "send_message", to=WIN, body="Investigate the second",
                                   reply_to=updates["messages"][-1]["id"])
            thread = await call(win, "get_conversation", conversation_id=follow_up["conversation_id"])
            assert thread["messages"][-1]["body"] == "Investigate the second"

            # Waiting returns what is new, not what is already unread.
            async def send_later():
                await anyio.sleep(1)
                await call(mac, "send_message", to=WIN, body="fresh")

            async with anyio.create_task_group() as group:
                group.start_soon(send_later)
                waited = await call(win, "check_messages", wait_seconds=20)
            assert [m["body"] for m in waited["messages"]] == ["fresh"]

            await call(win, "share_context", title="Auth notes", content="Details", tags=["auth"])
            assert (await call(mac, "get_shared_context", query="auth"))["entries"]
            await call(win, "report_status", state="idle")
            assert (await call(mac, "get_agent_status", agent_id=WIN))["agents"][0]["reported_state"] == "idle"

            refused = await mac.call_tool("claim_task", {"task_id": task_id})
            assert refused.is_error and "403" in refused.content[0].text

    anyio.run(run)
