"""#335 KeelBot on the person's own connected session: a turn is a work order for it, its report is the answer, Ask
mode puts back what the session changed, and with no session connected the chat says so (never another model)."""

import time

import pytest

from keel_engine.runtime import sessions
from keel_plugin_keelbot.chat import on_session

SESSION = {"provider": "session", "mode": "session", "model": "Claude Code"}


@pytest.fixture
def hub(monkeypatch):
    monkeypatch.delenv("KEEL_FAKE", raising=False)
    h = sessions.Hub()
    monkeypatch.setattr(sessions, "ACTIVE", h)
    return h


def new_chat(client, repo, **extra):
    r = client.post("/helper/sessions", json={"project_id": "demo", "root": str(repo), "model": SESSION, **extra})
    assert r.status_code == 200, r.text
    return r.json()


def wait_idle(client, sid, timeout=20):
    deadline = time.time() + timeout
    while time.time() < deadline:
        s = client.get(f"/helper/sessions/{sid}").json()
        if not s["busy"] and s["status"] != "running":
            return s
        time.sleep(0.02)
    raise AssertionError(f"chat {sid} still busy: {s}")


def the_order(h, timeout=20):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if h.tasks:
            return next(iter(h.tasks.values()))
        time.sleep(0.02)
    raise AssertionError("no work order came")


def answer(task, summary):
    fut = task.fut
    fut.get_loop().call_soon_threadsafe(fut.set_result, {"summary": summary, "status": "done", "client": "Claude Code"})


def test_resolve_takes_the_connected_session_of_the_project(hub):
    assert on_session.resolve(SESSION, "demo", hub)["session"] == ""
    s = hub.open("demo", "Claude Code")
    got = on_session.resolve(SESSION, "demo", hub)
    assert got["session"] == s.id and got["provider"] == "session" and got["model"] == "Claude Code"
    hub.open("other", "Codex")
    assert on_session.resolve({**SESSION, "session": "gone"}, "demo", hub)["session"] == s.id


def test_a_turn_on_the_session_is_a_work_order_and_its_report_is_the_answer(client, repo, hub):
    s = hub.open("demo", "Claude Code")
    chat = new_chat(client, repo)
    r = client.post(f"/helper/sessions/{chat['id']}/turn", json={"text": "Where does the package start?"})
    assert r.status_code == 200, r.text
    task = the_order(hub)
    assert task.session == s.id and task.tid == chat["id"]
    assert task.order["read_only"] is True and "Where does the package start?" in task.order["instructions"]
    answer(task, "It starts in src/scores/__init__.py:1.")
    done = wait_idle(client, chat["id"])
    last = done["messages"][-1]
    assert last["role"] == "helper" and "src/scores/__init__.py:1" in last["text"]
    assert last["data"]["provider"] == "session" and last["data"]["cost_usd"] == 0


def test_the_next_order_carries_the_chat_so_far(client, repo, hub):
    hub.open("demo", "Claude Code")
    chat = new_chat(client, repo)
    client.post(f"/helper/sessions/{chat['id']}/turn", json={"text": "What is pets.py for?"})
    answer(the_order(hub), "pets.py keeps the pets.")
    wait_idle(client, chat["id"])
    client.post(f"/helper/sessions/{chat['id']}/turn", json={"text": "And its tests?"})
    task = the_order(hub)
    assert "pets.py keeps the pets." in task.order["instructions"]
    answer(task, "test_pets.py.")
    wait_idle(client, chat["id"])


def test_ask_mode_puts_back_what_the_session_changed(client, repo, hub):
    hub.open("demo", "Claude Code")
    chat = new_chat(client, repo)
    target = repo / "README.md"
    before = target.read_text() if target.exists() else None
    client.post(f"/helper/sessions/{chat['id']}/turn", json={"text": "Tidy the readme"})
    task = the_order(hub)
    target.write_text("changed by the session\n")
    answer(task, "I changed the readme.")
    wait_idle(client, chat["id"])
    assert (target.read_text() if target.exists() else None) == before


def test_no_connected_session_says_so_and_never_switches(client, repo, hub):
    chat = new_chat(client, repo)
    client.post(f"/helper/sessions/{chat['id']}/turn", json={"text": "Hello?"})
    done = wait_idle(client, chat["id"])
    last = done["messages"][-1]
    assert last["role"] == "note" and "No agent session is connected" in last["text"]
    assert done["status"] == "failed" and not hub.tasks
    assert last["data"]["provider"] == "session"
