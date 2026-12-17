"""#267 the pause a flow's connection needs, kept in the flow's state with what was about to run (plan 4.4, 4.9a).

A model call of the flow goes through Compiler._dispatch. When the connection is not ready (NotConnected) or the flow
runs on a connected session and the call needs keel's own agent (NeedsSwitch), the node does not ask right there: it may
have taken an answer already in this run (the suite gate's "Let KeelBot fix it"), and keel asks at most one question per
node run. The node wrapper writes `state.pending` instead and runs the step again:

    {"step", "kind": "not_connected" | "needs_switch", "why", "action": {"kind": "step" | "keelbot_fix", ...},
     "targets": [{"name", "label"}]}        (needs_switch: the API connections a person may pick)

The step's next run asks the pending question first, as its only one, and handles the answer before the step's own
code runs again: stop ends the flow; try again checks the connection and then runs the saved action; a person's switch
(only a person: runtime/switches.py checks it at the resume) runs the saved action on the chosen connection.
"""

from __future__ import annotations

from langgraph.graph import END

from ..models import connection as conn_mod

NOT_CONNECTED = "not_connected"
NEEDS_SWITCH = "needs_switch"
# #271 the not-connected pause's answer once the connection is set up
RETRY_LABEL = "I set it up: check again"
KIND = "connection"          # the question kind: run_mode never answers a needs_switch one (PERSON)


def of(state: dict, step_id: str) -> dict | None:
    p = state.get("pending")
    return p if isinstance(p, dict) and p.get("step") == step_id else None


def targets(ctx) -> list[dict]:
    """The API connections a person may move one step (or a goldfish review) to: the ready ones the api named."""
    out = []
    for c in ctx.ready_connections or []:
        if isinstance(c, dict) and c.get("kind", "api") == "api" and c.get("provider") not in (None, "fake"):
            out.append({"name": conn_mod.name(c), "label": conn_mod.label(c), "connection": c})
    return out


def leave(comp, step, state: dict, exc: BaseException) -> dict:
    """The state update that leaves the pause for the step's next run (the node returns goto step.id)."""
    ctx = comp.ctx
    kind = NEEDS_SWITCH if isinstance(exc, conn_mod.NeedsSwitch) else NOT_CONNECTED
    why = str(getattr(exc, "why", "") or exc)
    action = dict(getattr(exc, "action", None) or {"kind": "step"})
    pend = {"step": step.id, "kind": kind, "why": why, "action": action,
            "connection": conn_mod.label(getattr(exc, "connection", None) or ctx.connection)}
    if kind == NEEDS_SWITCH:
        pend["targets"] = [{"name": t["name"], "label": t["label"]} for t in targets(ctx)]
    ctx.emit("connection.pending", step=step.id, data={"kind": kind, "why": why, "action": action.get("kind")})
    return {"pending": pend, "note": f"{step.name}: {why}"[:300]}


def question(comp, step, pend: dict) -> tuple[dict, str]:
    """(the question, the run-mode kind it is asked as)."""
    if pend.get("kind") == NEEDS_SWITCH:
        tg = pend.get("targets") or []
        goldfish = (pend.get("action") or {}).get("kind") == "start_flow"
        if goldfish:
            title = "Where does the goldfish review run?"
            detail = ("The goldfish review runs keel's own agents (fresh reviewers that did not write the plan), and this "
                      f"flow runs on {comp.ctx.connection.get('label') or conn_mod.label(comp.ctx.connection)}. Run it on "
                      "one of your API connections (your API key, tokens are used), or cancel and decide at the plan gate.")
        else:
            title = "Run this step on an API connection?"
            detail = (f"{pend.get('why')}\n\nOnly you can send it to another connection: pick one of your API connections "
                      "for this one step (your API key, tokens are used), or stop the flow.")
        if not tg:
            detail += "\n\nNo API connection is set up: add one in Settings › Models & keys."
        choices = ["switch", "cancel" if goldfish else "stop"]
        info = [{"name": "switch", "label": "Run it on the connection I pick", "why": "none",
                 "description": "only a person picks it: " + (", ".join(t["label"] for t in tg) or "none is set up")},
                {"name": choices[1], "label": "Cancel" if goldfish else "Stop the flow", "why": "optional",
                 "description": "back to the plan gate; nothing starts" if goldfish else "stop here; the commits so far stay"}]
        q = {"step": step.id, "kind": KIND, "title": title, "detail": detail, "options": ["approve", "reject"],
             "choices": choices, "choice_info": info, "labels": {"approve": "Run it there", "reject": info[1]["label"]},
             "person": True, "person_choices": ["switch"], "targets": tg, "pending": NEEDS_SWITCH,
             "summary": [f"◆ {title}", f"⏸ {pend.get('connection')}"]}
        return q, KIND
    title = f"{pend.get('connection')}: not connected"
    q = {"step": step.id, "kind": KIND, "title": title,
         # #271 the answer is to set the connection up first: the button says so (a plain "Try again" fails the same way)
         "detail": (f"{pend.get('why')} First add it in Settings › Models & keys, then press \"{RETRY_LABEL}\"; or stop "
                    "the flow. keel does not switch to another connection by itself."),
         "options": ["approve", "reject"], "choices": ["retry", "stop"],
         "choice_info": [{"name": "retry", "label": RETRY_LABEL, "why": "none",
                          "description": "after you set it up in Settings › Models & keys: check the connection again"},
                         {"name": "stop", "label": "Stop the flow", "why": "optional", "description": "stop here"}],
         "labels": {"approve": RETRY_LABEL, "reject": "Stop the flow"}, "pending": NOT_CONNECTED,
         "summary": [f"✕ {pend.get('why')}"]}
    return q, "failure"


async def answer(comp, i: int, step, state: dict, run):
    """The step's run while a pause waits. Not answered yet: ask it (this run's only question) and handle the answer;
    try again and a person's switch end this run with the pause marked approved. Approved: run the saved action now,
    with no question before it (`run(state)` runs the step's own code). Returns (update, goto)."""
    pend = of(state, step.id) or {}
    if pend.get("approved"):
        return await _go_on(comp, step, state, pend, run)
    ctx = comp.ctx
    q, gate = question(comp, step, pend)
    ans, extra = comp._ask(state, q, gate=gate)
    ans = ans or {}
    payload = ans.get("payload") or {}
    choice = str(payload.get("choice") or ("retry" if ans.get("decision") == "approve" and pend.get("kind") == NOT_CONNECTED
                                            else "switch" if ans.get("decision") == "approve" else "stop"))
    why = (ans.get("why") or "").strip()
    ctx.emit("gate.decided", step=step.id, data={"gate": q["title"], "decision": ans.get("decision"), "choice": choice,
                                                 "why": why, **({"by": ans["by"]} if ans.get("by") else {})})
    if choice == "cancel":
        then = getattr(step, "then", None)
        goto = then if then and then in comp.nav.index else comp.nav.after(i)
        return {**extra, "pending": None, "note": f"{step.name}: cancelled; nothing started"}, goto
    if choice not in ("retry", "switch") or ans.get("decision") == "reject":
        note = f"{step.name}: stopped ({pend.get('why') or 'the connection'})" + (f": {why}" if why else "")
        return {**extra, **comp._booked(state), "pending": None, "status": "stopped", "error": note[:500],
                "note": note[:300]}, END
    if choice == "switch":
        target = ans.get("switch_to")
        if not isinstance(target, dict):         # the resume checks it (switches.check); without it: ask again
            return {**extra, "note": f"{step.name}: no connection was picked"}, step.id
        sw = {"step": step.id, "to": target, "attempt": ans.get("attempt"), "by": ans.get("by") or "a person"}
        ctx.emit("connection.switched", step=step.id, data={"to": conn_mod.label(target), "by": sw["by"],
                                                            "attempt": sw["attempt"]})
        return {**extra, "pending": {**pend, "approved": True},
                "data": {**(state.get("data") or {}), "switch": sw},
                "note": f"{step.name}: runs on {conn_mod.label(target)} this once (chosen by {sw['by']})"}, step.id
    why_not = conn_mod.ready(ctx.connection, ctx.keys)
    if why_not:
        return {**extra, "pending": {**pend, "why": why_not}, "note": f"{step.name}: {why_not}"[:300]}, step.id
    return {**extra, "pending": {**pend, "approved": True}, "note": f"{step.name}: connected; trying again"}, step.id


async def _go_on(comp, step, state: dict, pend: dict, run):
    """The approved pause's saved action, in a new run of the step (no question before it)."""
    run_state = {**state, "pending": None}
    action = pend.get("action") or {}
    if action.get("kind") == "keelbot_fix":
        done = await comp._keelbot_fix(step, run_state, str(action.get("text") or ""))
        return {"pending": None, "note": f"{step.name}: KeelBot {done}; checked again", "feedback": None}, step.id
    update, goto = await run(run_state)
    update = dict(update or {})
    update.setdefault("pending", None)
    return update, goto
