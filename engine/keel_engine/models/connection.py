"""#267 one connection per flow: the connection a flow runs on, and the rules every model call of the flow follows.

A flow is started on ONE connection (docs/plans/flow-connection.md):

    {"kind": "api", "provider": "claude", "model": {...}, "label": "Anthropic · sonnet"}
    {"kind": "api", "provider": "local", "endpoint": "gpu-box", "model": {... "gpu-box/qwen3"}, "label": ...}
    {"kind": "api", "provider": "fake", "why": "picked | demo | KEEL_FAKE", "model": FAKE, "label": ...}
    {"kind": "session", "session": "<id>", "client": "Claude Code", "label": "Connected session · Claude Code"}
    {"kind": "legacy"}       a flow from before #267: its models as they were (never for a new flow)

Every model call of a flow goes to that connection: a model on another one is replaced by the connection's model
(`thread_models.pin`), a connection that is not ready stops the call (`ready`), and the call gets only the
connection's keys (`dispatch_keys`). keel never switches by itself; only a person's answer does (runtime/switches.py).
"""

from __future__ import annotations

import json

from . import local as local_mod

FAKE = {"provider": "fake", "mode": "api", "model": "fake"}
API_PROVIDERS = ("claude", "codex", "copilot", "vertex", "local", "fake")
LABELS = {"claude": "Anthropic", "codex": "OpenAI", "copilot": "GitHub Copilot", "vertex": "Vertex AI",
          "local": "Local", "fake": "Fake model"}
# the key names that carry a provider's login or config: only the connection's own may reach a call
KEY_NAMES = ("claude", "codex", "copilot", "copilot_login", "vertex", "local")
LEGACY = {"kind": "legacy", "label": "Several models (started before keel 0.45)"}


class BadConnection(ValueError):
    """A connection value that cannot be used (unknown provider, a legacy pin in a new start)."""


class NotConnected(BaseException):
    """The flow's connection is not ready for this call. A BaseException, like CancelledError and GraphBubbleUp: the
    `except Exception` handlers on the way (a re-ask, the librarian repair, the ladder's investigator) must not
    swallow it and go on without the call; the compiler's node wrapper turns it into the flow's pending pause."""

    def __init__(self, why: str, connection: dict | None = None):
        super().__init__(why)
        self.why = why
        self.connection = connection or {}


class NeedsSwitch(BaseException):
    """A call of keel's own agent in a flow that runs on a connected session: only a person may send it elsewhere."""

    def __init__(self, why: str, connection: dict | None = None):
        super().__init__(why)
        self.why = why
        self.connection = connection or {}


# ------------------------------------------------------------------ the value


def kind(conn: dict | None) -> str:
    return str((conn or {}).get("kind") or "legacy")


def is_legacy(conn: dict | None) -> bool:
    return kind(conn) == "legacy"


def is_session(conn: dict | None) -> bool:
    return kind(conn) == "session"


def model_label(m: dict | None) -> str:
    if not m:
        return "no model"
    p = str(m.get("provider") or "")
    return f"{LABELS.get(p, p)} · {m.get('model') or p}" + (f" ({m['effort']})" if m.get("effort") else "")


def label(conn: dict | None) -> str:
    """What the Flow page header and the step lines say: "Anthropic · sonnet", "Connected session · Claude Code"."""
    conn = conn or {}
    k = kind(conn)
    if k == "legacy":
        return LEGACY["label"]
    if k == "session":
        sid = str(conn.get("session") or "")
        return f"Connected session · {conn.get('client') or 'an MCP client'}" + (f" ({sid[:8]})" if sid else "")
    p = conn.get("provider")
    if p == "fake":
        return "Fake model (KEEL_FAKE=1)" if conn.get("why") == "KEEL_FAKE" else "Fake model"
    m = conn.get("model") or {}
    where = f" · {conn['endpoint']}" if p == "local" and conn.get("endpoint") else ""
    name = str(m.get("model") or "")
    if p == "local" and "/" in name:
        name = name.split("/", 1)[1]
    return f"{LABELS.get(p, p)}{where}" + (f" · {name}" if name else "")


def name(conn: dict | None) -> str:
    """The short name MCP and the api use: claude, local:gpu-box, session:<id>, fake."""
    conn = conn or {}
    if is_session(conn):
        return f"session:{conn.get('session') or ''}"
    if is_legacy(conn):
        return "legacy"
    p = str(conn.get("provider") or "")
    return f"local:{conn['endpoint']}" if p == "local" and conn.get("endpoint") else p


def _local_endpoint_of(model_id: str) -> str | None:
    head, sep, _rest = (model_id or "").partition("/")
    return head if sep else None


def same(conn: dict | None, model: dict | None) -> bool:
    """Is this model on the connection? (the plan's identity table, 4.1). Legacy: every model is."""
    if is_legacy(conn):
        return True
    if not model or is_session(conn):
        return False
    p = (conn or {}).get("provider")
    if model.get("provider") != p:
        return False
    if p == "local":
        ep = (conn or {}).get("endpoint")
        return not ep or _local_endpoint_of(str(model.get("model") or "")) == ep
    return True


def own_model(conn: dict | None) -> dict | None:
    """The connection's model: what a step gets when its own model is on another connection."""
    if not conn or is_legacy(conn) or is_session(conn):
        return None
    if conn.get("provider") == "fake":
        return dict(conn.get("model") or FAKE)
    m = conn.get("model")
    return {k: v for k, v in dict(m).items() if v is not None} if isinstance(m, dict) and m.get("model") else None


def from_model(model: dict, why: str | None = None) -> dict:
    """An API connection for this model's provider (and its local server), with this model as its own."""
    p = str(model.get("provider") or "")
    if p not in API_PROVIDERS:
        raise BadConnection(f'keel has no connection called "{p}".')
    m = {k: v for k, v in model.items() if k in ("provider", "mode", "model", "effort") and v}
    m["mode"] = "api"
    out: dict = {"kind": "api", "provider": p, "model": m}
    if p == "local":
        ep = _local_endpoint_of(str(m.get("model") or ""))
        if ep:
            out["endpoint"] = ep
    if p == "fake" and why:
        out["why"] = why
    out["label"] = label(out)
    return out


def parse(value, models: dict | None = None) -> dict:
    """A connection from a start body: the object, or a short name ("claude", "local:gpu-box", "session:<id>").
    The connection's model: the one in the value, else the flow's default when it is on the connection."""
    if isinstance(value, dict):
        conn = dict(value)
    elif isinstance(value, str) and value.strip():
        v = value.strip()
        if v.startswith("session:") or v == "session":
            conn = {"kind": "session", "session": v.partition(":")[2]}
        elif v.startswith("local:"):
            conn = {"kind": "api", "provider": "local", "endpoint": v.partition(":")[2]}
        else:
            conn = {"kind": "api", "provider": v}
    else:
        raise BadConnection("connection is missing.")
    k = conn.get("kind") or ("session" if conn.get("session") else "api")
    conn["kind"] = k
    if k == "legacy":
        raise BadConnection("A new flow cannot start without a connection (legacy is only for flows from before keel 0.45).")
    if k == "session":
        if not str(conn.get("session") or "").strip():
            raise BadConnection("Name the connected session: session:<id>.")
        conn["label"] = label(conn)
        return conn
    if k != "api":
        raise BadConnection(f'connection kind "{k}" is not api or session.')
    p = str(conn.get("provider") or "")
    if p not in API_PROVIDERS:
        raise BadConnection(f'keel has no connection called "{p}".')
    if not own_model(conn):
        default = (models or {}).get("default")
        if p == "fake":
            conn["model"] = dict(FAKE)
        elif default and same(conn, default):
            conn["model"] = {**{k2: v for k2, v in default.items() if k2 in ("provider", "mode", "model", "effort") and v},
                             "mode": "api"}
        else:
            raise BadConnection(f"The connection {label(conn)} has no model: pass its model.")
    if p == "local" and not conn.get("endpoint"):
        ep = _local_endpoint_of(str(conn["model"].get("model") or ""))
        if ep:
            conn["endpoint"] = ep
    conn["label"] = label(conn)
    return conn


# ------------------------------------------------------------------ ready, and the keys of one call


def _local_cfg(keys: dict | None) -> dict:
    return local_mod.parse((keys or {}).get("local"))


def ready(conn: dict | None, keys: dict | None) -> str | None:
    """None when the connection can take a model call with these keys; else why not (plain words). Sessions are
    checked by the session hub, not here."""
    if is_legacy(conn) or is_session(conn):
        return None
    from . import key_for

    p = (conn or {}).get("provider")
    keys = keys or {}
    lab = label(conn)
    if p == "fake":
        return None
    if p in ("claude", "codex"):
        return None if key_for(p, keys) else f"connection {lab} is not connected: keel has no API key for {LABELS[p]}."
    if p == "copilot":
        if key_for("copilot", keys) or keys.get("copilot_login") == "machine":
            return None
        return (f"connection {lab} is not connected: keel has no GitHub token, and this computer's GitHub login was "
                "not tested yet.")
    if p == "vertex":
        from . import vertex as vertex_mod

        cfg = vertex_mod.parse(keys.get("vertex"))
        if cfg.get("project") and cfg.get("region"):
            return None
        return f"connection {lab} is not connected: Vertex AI is not set up (it needs a project and a region)."
    if p == "local":
        eps = local_mod.endpoints(_local_cfg(keys))
        ep = (conn or {}).get("endpoint")
        if not eps:
            return f"connection {lab} is not connected: keel has no local model server."
        if ep and not any(e["name"] == ep for e in eps):
            return f"connection {lab} is not connected: keel has no local model server called {ep}."
        return None
    return f"connection {lab} is not connected."


def dispatch_keys(conn: dict | None, keys: dict | None) -> dict:
    """The keys one model call of this flow gets: the connection's own provider only; for a local server only that
    server's config. Every other key of the flow stays (plugins' keys, MCP env) but no other provider's login."""
    keys = dict(keys or {})
    if is_legacy(conn):
        return keys
    mine = set()
    if not is_session(conn):
        p = (conn or {}).get("provider")
        mine = {p} | ({"copilot_login"} if p == "copilot" else set())
    out = {k: v for k, v in keys.items() if k not in KEY_NAMES or k in mine}
    if (conn or {}).get("provider") == "local" and "local" in out:
        cfg = _local_cfg(keys)
        if conn.get("endpoint"):
            eps = [e for e in local_mod.endpoints(cfg) if e["name"] == conn["endpoint"]]
            out["local"] = json.dumps({**cfg, "endpoints": eps})
        elif len(local_mod.endpoints(cfg)) != 1:
            out.pop("local")          # #267 no server named among several: none of them (never the whole bundle)
    return out


def canonical_local(model: dict | None, keys: dict | None) -> dict | None:
    """A local model's id as <server>/<model>: a bare id names the only server there is (local.split's rule), resolved
    once at the start against every configured server, so a server added later does not change it."""
    if not model or model.get("provider") != "local" or "/" in str(model.get("model") or ""):
        return model
    eps = local_mod.endpoints(_local_cfg(keys))
    if len(eps) == 1 and model.get("model"):
        return {**model, "model": f"{eps[0]['name']}/{model['model']}"}
    return model
