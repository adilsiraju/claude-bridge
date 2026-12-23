"""The twelve scenarios from the brief."""

import threading
import time

import pytest

from bridge_mcp.client import BridgeClient, BridgeError, ClientConfig
from conftest import MAC, WIN


def make_task(mac, title="Review auth"):
    return mac.post("/tasks", {
        "to": WIN, "title": title, "description": "Inspect the authentication module.",
        "constraints": "Do not modify any files.",
    })["task_id"]


def claim(client, task_id, **extra):
    return client.post(f"/tasks/{task_id}/claim", {"session_id": client.session_id, **extra})


def test_message_acknowledge_and_reply(mac, win):  # 1, 2, 3
    sent = mac.post("/messages", {"to": WIN, "body": "Hello from the Mac"})

    inbox = win.get("/messages/unread")
    assert inbox["unread_total"] == 1
    message = inbox["messages"][0]
    assert (message["sender_id"], message["body"]) == (MAC, "Hello from the Mac")
    assert win.get("/messages/unread")["unread_total"] == 1  # reading is not acknowledging

    win.post(f"/messages/{message['id']}/read")
    assert win.get("/messages/unread")["unread_total"] == 0

    reply = win.post("/messages", {"to": MAC, "body": "Got it", "reply_to": message["id"]})
    assert reply["conversation_id"] == sent["conversation_id"]
    assert mac.get("/messages/unread")["messages"][0]["reply_to"] == message["id"]
    history = mac.get("/messages/history", conversation_id=sent["conversation_id"])
    assert [m["body"] for m in history["messages"]] == ["Hello from the Mac", "Got it"]


def test_task_lifecycle(mac, win):  # 4, 5, 6, 7, 8
    task_id = make_task(mac)
    assert "Do not modify any files." in win.get("/messages/unread")["messages"][0]["body"]
    assert win.get("/tasks", status="pending")["tasks"][0]["task_id"] == task_id

    assert claim(win, task_id)["status"] == "claimed"
    progress = win.post(f"/tasks/{task_id}/update", {
        "session_id": win.session_id, "status": "in_progress", "note": "Beginning review.",
    })
    assert progress["status"] == "in_progress"
    win.post(f"/tasks/{task_id}/complete", {
        "session_id": win.session_id, "result": "Found three issues.",
    })

    final = mac.get(f"/tasks/{task_id}")
    assert (final["status"], final["result"]) == ("completed", "Found three issues.")
    assert [e["event"] for e in final["events"]] == ["created", "claimed", "progress", "completed"]
    updates = mac.get("/messages/unread")["messages"]
    assert [m["task_id"] for m in updates] == [task_id] * 3
    assert "Found three issues." in updates[-1]["body"]


@pytest.mark.parametrize("round_", range(5))
def test_simultaneous_claim_has_one_winner(bridge, mac, round_):  # 9
    task_id = make_task(mac)
    contenders = [bridge.client(WIN) for _ in range(8)]  # separate sessions
    barrier = threading.Barrier(len(contenders))
    won, lost = [], []

    def attempt(client):
        barrier.wait()
        try:
            claim(client, task_id)
            won.append(client)
        except BridgeError as error:
            lost.append(str(error))

    threads = [threading.Thread(target=attempt, args=(c,)) for c in contenders]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(won) == 1
    assert len(lost) == 7 and all("409" in e for e in lost)
    events = mac.get(f"/tasks/{task_id}")["events"]
    assert [e["event"] for e in events].count("claimed") == 1


def test_invalid_and_revoked_tokens_rejected(bridge, mac):  # 10
    for token in ("x", "cbr_wrong", bridge.tokens[MAC] + "x"):
        intruder = BridgeClient(ClientConfig(bridge.url, token, MAC), retry_delays=())
        for path in ("/health", "/messages/unread", "/tasks", "/context", "/status"):
            with pytest.raises(BridgeError, match="401"):
                intruder.get(path)

    from server.app.admin import main as admin
    admin(["revoke", MAC])
    with pytest.raises(BridgeError, match="401"):
        mac.get("/health")


def test_client_rides_out_an_outage(bridge):  # 11
    mac = bridge.client(MAC, retry_delays=(0.3,) * 30)
    bridge.stop()
    restarter = threading.Thread(target=lambda: (time.sleep(1.5), bridge.start()))
    restarter.start()
    mac.post("/messages", {"to": WIN, "body": "sent during an outage"})
    restarter.join()
    assert bridge.client(WIN).get("/messages/unread")["unread_total"] == 1


def test_gives_up_with_a_clear_error(bridge):
    mac = bridge.client(MAC, retry_delays=(0.1,))
    bridge.stop()
    with pytest.raises(BridgeError, match="unreachable"):
        mac.get("/health")


def test_history_persists_across_restart(bridge, mac, win):  # 12
    task_id = make_task(mac)
    mac.post("/context", {"title": "Note", "content": "Tokens expire after 1h", "tags": ["auth"]})
    bridge.stop()
    bridge.start()
    assert len(win.get("/messages/history", task_id=task_id)["messages"]) == 1
    assert win.get("/tasks")["tasks"][0]["task_id"] == task_id
    assert win.get("/context", tag="auth")["entries"][0]["title"] == "Note"
