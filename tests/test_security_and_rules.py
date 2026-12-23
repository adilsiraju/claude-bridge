"""Permissions, visibility, idempotency, validation and task rules."""

import httpx
import pytest

from bridge_mcp.client import BridgeError
from conftest import MAC, THIRD, WIN
from test_scenarios import claim, make_task


def raw_post(bridge, agent, path, body):
    return httpx.post(
        bridge.url + path, json=body, trust_env=False,
        headers={"Authorization": f"Bearer {bridge.tokens[agent]}"},
    )


def test_third_agent_sees_only_its_own(bridge, mac, win):
    bridge.add_agent(THIRD)
    third = bridge.client(THIRD)
    sent = mac.post("/messages", {"to": WIN, "body": "private"})
    task_id = make_task(mac)
    mac.post("/context", {"title": "For Windows", "content": "x", "audience": WIN})
    mac.post("/context", {"title": "For all", "content": "y"})

    assert third.get("/messages/unread")["messages"] == []
    assert third.get("/messages/history", conversation_id=sent["conversation_id"])["messages"] == []
    assert third.get("/tasks")["tasks"] == []
    assert [e["title"] for e in third.get("/context")["entries"]] == ["For all"]
    for attempt in (
        lambda: third.get(f"/tasks/{task_id}"),
        lambda: claim(third, task_id),
        lambda: third.post(f"/messages/{sent['message_id']}/read"),
        lambda: third.post("/messages", {"to": WIN, "body": "hi", "reply_to": sent["message_id"]}),
        lambda: third.post("/messages", {"to": WIN, "body": "hi", "conversation_id": sent["conversation_id"]}),
        lambda: third.post("/messages", {"to": WIN, "body": "hi", "task_id": task_id}),
    ):
        with pytest.raises(BridgeError, match="404"):
            attempt()


def test_scopes(bridge, mac):
    bridge.add_agent(THIRD, "--scopes", "messages")
    third = bridge.client(THIRD)
    third.post("/messages", {"to": MAC, "body": "allowed"})
    for path, body in (
        ("/tasks", {"to": MAC, "title": "t", "description": "d"}),
        ("/context", {"title": "t", "content": "c"}),
        ("/status", {"state": "busy"}),
    ):
        with pytest.raises(BridgeError, match="403"):
            third.post(path, body)


def test_sender_cannot_be_forged(bridge):
    response = raw_post(bridge, MAC, "/messages",
                        {"request_id": "r1", "to": WIN, "body": "x", "sender_id": WIN})
    assert response.status_code == 422


def test_duplicate_request_runs_once(bridge, win):
    body = {"request_id": "same-id", "to": WIN, "body": "only once"}
    first = raw_post(bridge, MAC, "/messages", body)
    second = raw_post(bridge, MAC, "/messages", body)
    assert first.json() == second.json()
    assert win.get("/messages/unread")["unread_total"] == 1
    assert raw_post(bridge, MAC, "/messages", {**body, "body": "changed"}).status_code == 409


def test_secrets_rejected_and_never_logged_or_stored(bridge, mac):
    secret = "sk-ant-" + "a1B2" * 10
    response = raw_post(bridge, MAC, "/messages", {"request_id": "s", "to": WIN, "body": secret})
    assert response.status_code == 422 and secret not in response.text
    with pytest.raises(BridgeError, match="credential"):
        mac.post("/context", {"title": "key", "content": f"token is {bridge.tokens[WIN]}"})
    mac.post("/messages", {"to": WIN, "body": "ordinary-body-marker"})

    log = bridge.log.read_text(encoding="utf-8")
    assert "POST /messages" in log
    for hidden in (secret, "ordinary-body-marker", *bridge.tokens.values()):
        assert hidden not in log
    bridge.stop()  # flushes the WAL into the database file
    stored = b"".join(p.read_bytes() for p in bridge.dir.glob("bridge.db*"))
    for hidden in (secret, *bridge.tokens.values()):
        assert hidden.encode() not in stored


def test_size_limits_and_docs_disabled(bridge):
    huge = {"request_id": "h", "to": WIN, "body": "x" * 600_000}
    assert raw_post(bridge, MAC, "/messages", huge).status_code == 413
    long = {"request_id": "l", "to": WIN, "body": "x" * 40_000}
    assert raw_post(bridge, MAC, "/messages", long).status_code == 422
    for path in ("/docs", "/redoc", "/openapi.json"):
        headers = {"Authorization": f"Bearer {bridge.tokens[MAC]}"}
        assert httpx.get(bridge.url + path, headers=headers, trust_env=False).status_code == 404


def test_task_rules(bridge, mac, win):
    task_id = make_task(mac)
    other_session = bridge.client(WIN)
    complete = {"result": "done"}

    with pytest.raises(BridgeError, match="403"):
        claim(mac, task_id)  # creator is not the assignee
    with pytest.raises(BridgeError, match="409"):
        win.post(f"/tasks/{task_id}/complete", {"session_id": win.session_id, **complete})

    claim(win, task_id)
    with pytest.raises(BridgeError, match="409"):
        claim(win, task_id)  # a second claim in one session (e.g. a subagent)
    with pytest.raises(BridgeError, match="409"):
        claim(other_session, task_id)
    with pytest.raises(BridgeError, match="409"):
        other_session.post(f"/tasks/{task_id}/complete",
                           {"session_id": other_session.session_id, **complete})

    claim(other_session, task_id, takeover=True)
    with pytest.raises(BridgeError, match="409"):
        win.post(f"/tasks/{task_id}/complete", {"session_id": win.session_id, **complete})

    with pytest.raises(BridgeError, match="403"):
        win.post(f"/tasks/{task_id}/update", {"session_id": win.session_id, "status": "cancelled"})
    win.post(f"/tasks/{task_id}/update",
             {"session_id": win.session_id, "status": "pending", "force": True})
    assert claim(win, task_id)["status"] == "claimed"

    mac.post(f"/tasks/{task_id}/update", {"session_id": mac.session_id, "status": "cancelled"})
    with pytest.raises(BridgeError, match="409"):
        claim(win, task_id)


def test_status_reports(mac, win):
    win.post("/status", {"state": "busy", "note": "reviewing"})
    [entry] = mac.get("/status", agent_id=WIN)["agents"]
    assert (entry["reported_state"], entry["stale"]) == ("busy", False)
    everyone = {a["agent_id"]: a for a in mac.get("/status")["agents"]}
    assert everyone[MAC]["stale"] is True  # never reported
    with pytest.raises(BridgeError, match="404"):
        mac.get("/status", agent_id="nobody")


def test_hidden_characters_rejected(bridge, mac):
    for body in ("hi \u202e there", "hi " + chr(0xE0041), "esc \x1b[2J"):
        with pytest.raises(BridgeError, match="invisible"):
            mac.post("/messages", {"to": WIN, "body": body})
    with pytest.raises(BridgeError, match="single line"):
        mac.post("/tasks", {"to": WIN, "title": "a\n(status: completed)", "description": "d"})
    mac.post("/messages", {"to": WIN, "body": "line one\r\n\tline two \U0001f600"})


def test_unauthenticated_requests_learn_nothing(bridge):
    for method, path in (("GET", "/nope"), ("GET", "/health/"), ("DELETE", "/health"), ("POST", "/messages")):
        response = httpx.request(method, bridge.url + path, content=b"{bad", trust_env=False)
        assert response.status_code == 401


def test_task_context_stays_between_participants(bridge, mac, win):
    bridge.add_agent(THIRD)
    task_id = make_task(mac)
    win.post("/context", {"title": "Finding", "content": "private", "task_id": task_id})
    assert bridge.client(THIRD).get("/context")["entries"] == []
    assert mac.get("/context")["entries"][0]["title"] == "Finding"


def test_task_permissions(bridge, mac):
    bridge.add_agent(THIRD, "--scopes", "messages")
    with pytest.raises(BridgeError, match="403"):
        bridge.client(THIRD).get("/tasks")
    with pytest.raises(BridgeError, match="422"):
        mac.post("/tasks", {"to": THIRD, "title": "t", "description": "d"})


def test_revoke_retires_queued_work(bridge, mac, win):
    task_id = make_task(mac)
    from server.app.admin import main as admin
    admin(["revoke", MAC])
    assert win.get("/messages/unread")["messages"] == []
    with pytest.raises(BridgeError, match="409"):
        claim(win, task_id)


def test_large_inbox_is_paged(mac, win):
    for _ in range(4):
        mac.post("/messages", {"to": WIN, "body": "x" * 30_000})
    inbox = win.get("/messages/unread")
    assert (len(inbox["messages"]), inbox["unread_total"]) == (1, 4)
    history = win.get("/messages/history")
    assert len(history["messages"]) == 1 and history["has_more"]


class LoseResponses(httpx.HTTPTransport):
    """Deliver requests to the server, then lose the first `lose` responses."""

    def __init__(self, lose):
        super().__init__(verify=False)
        self.lose = lose

    def handle_request(self, request):
        response = super().handle_request(request)
        if self.lose:
            self.lose -= 1
            response.read()
            raise httpx.ReadTimeout("response lost", request=request)
        return response


def lossy_client(bridge, lose, retries):
    client = bridge.client(MAC, retry_delays=(0.05,) * retries)
    client.http = httpx.Client(
        base_url=bridge.url, headers=client.http.headers, transport=LoseResponses(lose)
    )
    return client


def test_retry_after_lost_response_does_not_duplicate(bridge, win):
    lossy_client(bridge, lose=1, retries=2).post("/messages", {"to": WIN, "body": "once"})
    assert win.get("/messages/unread")["unread_total"] == 1


def test_repeating_an_unanswered_write_does_not_duplicate(bridge, win):
    client = lossy_client(bridge, lose=2, retries=1)
    with pytest.raises(BridgeError, match="unreachable"):
        client.post("/messages", {"to": WIN, "body": "once"})
    client.post("/messages", {"to": WIN, "body": "once"})
    assert win.get("/messages/unread")["unread_total"] == 1


def test_reads_work_while_database_is_locked(bridge, mac):
    import sqlite3

    lock = sqlite3.connect(bridge.db, isolation_level=None)
    lock.execute("BEGIN IMMEDIATE")
    try:
        assert mac.get("/health")["status"] == "ok"  # reads still work
    finally:
        lock.execute("ROLLBACK")
        lock.close()
