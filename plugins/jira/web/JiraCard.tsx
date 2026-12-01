// Connections › Jira: one card per project. Cloud (site URL, email, API token) or Server / Data Center (URL, personal
// access token); which tickets to bring in (project key, board, JQL); how often; the status mapping keel moves tickets
// with (found from Jira); the Jira reviewer field and the GitHub reviewers. The token is stored encrypted and never shown.
// Tools › Catalog: the MCP servers keel fills from these settings (mcp-atlassian). The Jira plugin's index.tsx puts
// both in their slots (plugins/jira). keel 0.18.57: Settings › Connections › Jira, one row per project that opens.

import { useEffect, useState } from "react";
import { agoText, EmptyState, ErrorBox, errorParts, Note, Pill, Section, Seg, Skeleton, Tile, TonePill, useApp, useLoad } from "@keel/web-sdk";
import {
  jiraApi, STATUS_LABEL, TASK_STATUSES, type JiraDiscovery, type JiraSave, type JiraTest, type JiraView, type TaskStatus,
} from "./jiraApi";

/** The Jira status keel uses when the mapping names none (the api's TaskStatus.DEFAULT_JIRA). */
const USUAL: Partial<Record<TaskStatus, string>> = {
  todo: "To Do", in_progress: "In Progress", in_review: "In Review", testing_pp: "Testing in PP", ready_prod: "Ready for Production", done: "Done",
};
const list = (s: string) => s.split(/[\s,]+/).map((x) => x.trim()).filter(Boolean);

function Mapping({ pid, view, onSaved }: { pid: string; view: JiraView; onSaved: (v: JiraView) => void }) {
  const { toast } = useApp();
  const [found, setFound] = useState<JiraDiscovery | null>(null);
  const [key, setKey] = useState("");
  const [map, setMap] = useState<Partial<Record<TaskStatus, string>>>(view.settings.status_map ?? {});
  const [field, setField] = useState(view.settings.reviewer_field ?? "");
  const [jiraRev, setJiraRev] = useState(view.settings.jira_reviewers.join(", "));
  const [ghRev, setGhRev] = useState(view.settings.github_reviewers.join(", "));
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<{ message: string; hint?: string } | null>(null);

  const discover = async () => {
    setBusy(true);
    setErr(null);
    try {
      const d = await jiraApi.discoverJira(pid, key.trim() || undefined);
      setFound(d);
      // fill the empty rows with the suggestion; what you chose stays
      setMap((m) => ({ ...d.suggested, ...Object.fromEntries(Object.entries(m).filter(([, v]) => v)) }));
      // a keel status with no match on the board is "do not move" (the api's suggestion): say how many, and to save
      const none = Object.values(d.suggested).filter((v) => v === "-").length;
      toast(`Found ${d.statuses.length} statuses and ${d.fields.length} reviewer field${d.fields.length === 1 ? "" : "s"}.` +
        (none ? ` ${none} keel status${none === 1 ? " has" : "es have"} no match: keel will not move the ticket for ${none === 1 ? "it" : "them"}. Save to keep it.` : ""));
    } catch (e) {
      setErr(errorParts(e));
    } finally {
      setBusy(false);
    }
  };
  const save = async () => {
    setBusy(true);
    setErr(null);
    try {
      const status_map = Object.fromEntries(Object.entries(map).filter(([, v]) => v)) as Partial<Record<TaskStatus, string>>;
      onSaved(await jiraApi.saveJira(pid, { status_map, reviewer_field: field, jira_reviewers: list(jiraRev), github_reviewers: list(ghRev) }));
      toast("Mapping and reviewers saved.");
    } catch (e) {
      setErr(errorParts(e));
    } finally {
      setBusy(false);
    }
  };
  const names = found?.statuses.map((s) => s.name) ?? [];
  const known = new Set([...names, ...(found?.transitions ?? []).flatMap((t) => [t.name, t.to])].map((n) => n.toLowerCase()));
  /** After "Find statuses": why a row will not move the ticket, or that its status is not on this board. */
  const note = (s: TaskStatus, v: string): string | null => {
    if (!found || !names.length) return null;
    if (v === "-" && found.suggested[s] === "-") return `No match on the board${USUAL[s] ? ` (no “${USUAL[s]}”)` : ""}: keel will not move the ticket.`;
    if (v && v !== "-" && !known.has(v.toLowerCase())) return `Jira has no status “${v}” here: a move would fail.`;
    if (!v && USUAL[s] && !known.has(USUAL[s]!.toLowerCase())) return `Jira has no “${USUAL[s]}” here: pick a status, or do not move.`;
    return null;
  };
  const fields = found?.fields ?? [];
  return (
    <div className="jr-map" data-testid="jira-mapping" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
      <div className="ss-inline">
        <input type="text" className="ss-input mono" aria-label="A ticket key to read its transitions (optional)" placeholder="ABC-1 (optional)" value={key}
          onChange={(e) => setKey(e.target.value)} style={{ width: 160 }} />
        <button className="ss-btn sm" style={{ minHeight: 40 }} type="button" onClick={discover} disabled={busy}>{busy && !found ? "Asking Jira…" : "Find statuses in Jira"}</button>
        <span className="ss-meta">keel moves the ticket to the status (or transition) named here when the task changes.</span>
      </div>
      {found?.transitions.length ? <p className="ss-meta jr-trans" style={{ margin: 0 }}>From {key.trim().toUpperCase()} Jira offers: {found.transitions.map((t) => `${t.name} → ${t.to}`).join(" · ")}</p> : null}
      <div className="ss-tablewrap" style={{ border: "1px solid var(--border)", borderRadius: 10, background: "var(--panel)" }}>
        <table className="ss-table jr-table" aria-label="Status mapping">
          <thead><tr><th>keel status</th><th>Jira status</th></tr></thead>
          <tbody>
            {TASK_STATUSES.map((s) => {
              const v = map[s] ?? "";
              const opts = [...new Set([...names, ...(v && v !== "-" ? [v] : [])])];
              return (
                <tr key={s}>
                  <td><b style={{ fontWeight: 500 }}>{STATUS_LABEL[s]}</b> <span className="ss-mono ss-meta ss-small">{s}</span></td>
                  <td>
                    <select className="ss-input" style={{ minHeight: 34 }} aria-label={`Jira status for ${STATUS_LABEL[s]}`} value={v} onChange={(e) => setMap((m) => ({ ...m, [s]: e.target.value }))}>
                      <option value="">{USUAL[s] ? `usual: ${USUAL[s]}` : "do not move (not mapped)"}</option>
                      {opts.map((n) => <option key={n} value={n}>{n}</option>)}
                      <option value="-">do not move the ticket</option>
                    </select>
                    {note(s, v) && <span className="ss-meta ss-small jr-note" style={{ display: "block", whiteSpace: "normal" }} data-testid={`jira-note-${s}`}>{note(s, v)}</span>}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <div className="ss-fields jr-revs" style={{ alignItems: "flex-start" }}>
        <div className="ss-label">
          <label htmlFor={`jr-field-${pid}`}>Jira reviewer field</label>
          <select className="ss-input" id={`jr-field-${pid}`} value={field} onChange={(e) => setField(e.target.value)}>
            <option value="">none</option>
            {[...new Set([...fields.map((f) => f.id), ...(field ? [field] : [])])].map((id) => {
              const f = fields.find((x) => x.id === id);
              return <option key={id} value={id}>{f ? `${f.name} (${id})` : id}</option>;
            })}
          </select>
          <span className="ss-help">A user picker in your Jira; keel fills it when the PR opens. {fields.length ? "" : "Find statuses to list the fields."}</span>
        </div>
        <div className="ss-label">
          <label htmlFor={`jr-jrev-${pid}`}>Jira reviewers</label>
          <input type="text" className="ss-input" id={`jr-jrev-${pid}`} value={jiraRev} onChange={(e) => setJiraRev(e.target.value)}
            placeholder={view.settings.kind === "cloud" ? "email or account id" : "user names"} />
        </div>
        <div className="ss-label">
          <label htmlFor={`jr-ghrev-${pid}`}>GitHub reviewers</label>
          <input type="text" className="ss-input" id={`jr-ghrev-${pid}`} value={ghRev} onChange={(e) => setGhRev(e.target.value)} placeholder="octocat, org/team" />
          <span className="ss-help">Asked on the PR (needs a GitHub token in Connections). A task can name its own.</span>
        </div>
      </div>
      {err && <ErrorBox error={err} />}
      <div><button className="ss-btn sm p" type="button" onClick={save} disabled={busy}>Save mapping and reviewers</button></div>
    </div>
  );
}

function JiraForm({ pid, view, onSaved, onRemoved }: { pid: string; view: JiraView; onSaved: (v: JiraView) => void; onRemoved: () => void }) {
  const { toast } = useApp();
  const s = view.settings;
  const [kind, setKind] = useState<"cloud" | "server">(s.kind ?? "cloud");
  const [url, setUrl] = useState(s.base_url ?? "");
  const [email, setEmail] = useState(s.email ?? "");
  const [token, setToken] = useState("");
  const [projectKey, setProjectKey] = useState(s.project_key ?? "");
  const [board, setBoard] = useState(s.board_id ?? "");
  const [jql, setJql] = useState(s.jql ?? "");
  const [poll, setPoll] = useState(String(s.poll_minutes ?? 5));
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<{ message: string; hint?: string } | null>(null);
  const [test, setTest] = useState<JiraTest | null>(null);
  const [removing, setRemoving] = useState(false);
  const id = (x: string) => `jr-${x}-${pid}`;

  const body = (): JiraSave => ({
    kind, base_url: url.trim(), email: kind === "cloud" ? email.trim() : "", project_key: projectKey.trim(), board_id: board.trim(), jql: jql.trim(),
    poll_minutes: Number(poll) || 0, ...(token.trim() ? { token: token.trim() } : {}),
  });
  const save = async () => {
    setBusy(true);
    setErr(null);
    try {
      const v = await jiraApi.saveJira(pid, body());
      setToken("");
      onSaved(v);
      toast("Jira connection saved. The token is encrypted.");
    } catch (e) {
      setErr(errorParts(e));
    } finally {
      setBusy(false);
    }
  };
  const runTest = async () => {
    setBusy(true);
    setTest(null);
    try {
      setTest(await jiraApi.testJira(pid, body()));
    } catch (e) {
      const p = errorParts(e);
      setTest({ ok: false, error: p.message, hint: p.hint });
    } finally {
      setBusy(false);
    }
  };
  const remove = async () => {
    try {
      await jiraApi.deleteJira(pid);
      toast("Jira connection removed. Tasks stay, with their history.");
      onRemoved();
    } catch (e) {
      setErr(errorParts(e));
    }
  };

  return (
    <div className="jr-form" style={{ display: "flex", flexDirection: "column", gap: 14 }}>
      <Seg label="Jira kind" value={kind} options={[["cloud", "Jira Cloud"], ["server", "Server / Data Center"]]} onChange={setKind} />
      <div className="ss-fields">
        <label className="ss-label" htmlFor={id("url")} style={{ flex: "2 1 260px" }}>{kind === "cloud" ? "Site URL" : "Jira URL"}
          <input type="text" className="ss-input mono" id={id("url")} value={url} onChange={(e) => setUrl(e.target.value)}
            placeholder={kind === "cloud" ? "https://your-site.atlassian.net" : "https://jira.example.com"} />
        </label>
        {kind === "cloud" && (
          <label className="ss-label" htmlFor={id("email")}>Email
            <input type="text" className="ss-input" id={id("email")} value={email} onChange={(e) => setEmail(e.target.value)} placeholder="you@example.com" autoComplete="off" />
          </label>
        )}
      </div>
      <div className="ss-label">
        <label htmlFor={id("token")}>{kind === "cloud" ? "API token" : "Personal access token"}</label>
        <input type="password" className="ss-input mono" id={id("token")} value={token} onChange={(e) => setToken(e.target.value)} autoComplete="off"
          placeholder={view.token_set ? `${view.token_hint ?? "••••"} (saved)` : "paste the token"} />
        <span className="ss-help">{kind === "cloud" ? "id.atlassian.com › Security › API tokens." : "Jira › Profile › Personal Access Tokens."} Stored encrypted; only the last characters are shown.</span>
      </div>
      <div className="ss-fields" style={{ alignItems: "flex-start" }}>
        <label className="ss-label" htmlFor={id("key")} style={{ flex: "1 1 120px" }}>Project key
          <input type="text" className="ss-input mono" id={id("key")} value={projectKey} onChange={(e) => setProjectKey(e.target.value)} placeholder="ABC" />
        </label>
        <label className="ss-label" htmlFor={id("board")} style={{ flex: "1 1 140px" }}>Board id (optional)
          <input type="text" className="ss-input mono" id={id("board")} value={board} onChange={(e) => setBoard(e.target.value)} placeholder="from …/boards/7" />
        </label>
        <div className="ss-label" style={{ flex: "1 1 140px" }}>
          <label htmlFor={id("poll")}>Sync every (minutes)</label>
          <input type="text" className="ss-input mono" id={id("poll")} inputMode="numeric" value={poll} onChange={(e) => setPoll(e.target.value)} />
          <span className="ss-help">0 = only when you press Sync now.</span>
        </div>
      </div>
      <div className="ss-label">
        <label htmlFor={id("jql")}>JQL (optional)</label>
        <input type="text" id={id("jql")} value={jql} onChange={(e) => setJql(e.target.value)} placeholder={view.default_jql} className="ss-input mono" />
        <span className="ss-help">Empty: your open tickets{projectKey.trim() && !board.trim() ? ` in ${projectKey.trim().toUpperCase()}` : ""}{board.trim() ? " on the board" : ""}. Now: <span className="ss-mono">{view.jql}</span></span>
      </div>
      {test && (
        <Note tone={test.ok ? "ok" : "err"} role="status">
          {test.ok ? `Test OK: logged in as ${test.user?.name ?? "?"}.` : `Test failed: ${test.error ?? "no answer"}`}
          {!test.ok && test.hint && <>{" "}<span>{test.hint}</span></>}
        </Note>
      )}
      {err && <ErrorBox error={err} />}
      <div className="ss-actions">
        <button className="ss-btn sm" type="button" onClick={runTest} disabled={busy || !url.trim()}>Test</button>
        <button className="ss-btn sm p" type="button" onClick={save} disabled={busy || !url.trim()}>{busy ? "Working…" : view.connected ? "Save" : "Connect"}</button>
        {view.connected && <button className="ss-btn sm q" type="button" onClick={() => setRemoving(true)}>Remove</button>}
      </div>
      {removing && (
        <div className="ss-confirm" role="group" aria-label="Confirm">
          <span>Remove this Jira connection and its token? Tasks stay in keel.</span>
          <button className="ss-btn sm dp" type="button" onClick={() => void remove()}>Remove</button>
          <button className="ss-btn sm" type="button" onClick={() => setRemoving(false)}>Keep</button>
        </div>
      )}
    </div>
  );
}

function JiraCard({ pid, name, current }: { pid: string; name: string; current: boolean }) {
  const r = useLoad(`jira:${pid}`, () => jiraApi.jira(pid));
  const v = r.data;
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (v && current && !v.connected) setOpen(true);
  }, [v?.connected, current]);
  const head = `jira-${pid}`;
  return (
    <article className="ss-list jr-card" aria-labelledby={head} data-testid={`jira-${pid}`}>
      <div className="ss-row0">
        <Tile>J</Tile>
        <span className="ss-grow">
          <b id={head} style={{ fontWeight: 600 }}>{name}</b>
          <span className="ss-meta">{v?.connected ? `${v.settings.kind === "server" ? "Jira Server" : "Jira Cloud"} · ${v.settings.base_url}` : "Jira is not connected: tasks stay local."}</span>
          {v?.connected && <span className="ss-meta ss-small">{v.last_sync_at ? `synced ${agoText(v.last_sync_at)}` : "not synced yet"}{v.me ? ` · as ${v.me.name}` : ""}</span>}
          {v?.last_sync_error && <span className="ss-small" style={{ color: "var(--bad)" }}>{v.last_sync_error}</span>}
        </span>
        {!v ? <span className="ss-meta">Checking…</span> : v.connected ? <TonePill tone="ok">connected</TonePill> : <TonePill tone="off">not connected</TonePill>}
        <button className={`ss-btn sm${v && !v.connected && !open ? " p" : ""}`} type="button" aria-expanded={open} aria-controls={`${head}-body`} onClick={() => setOpen((o) => !o)}>
          {open ? "Close" : v?.connected ? "Edit" : "Set up Jira"}
        </button>
      </div>
      {r.error && <div className="ss-row"><ErrorBox error={r.error} onRetry={() => void r.reload()} /></div>}
      {open && v && (
        <div className="jr-body" id={`${head}-body`} style={{ display: "flex", flexDirection: "column", gap: 14, padding: "16px 20px 20px", borderTop: "1px solid var(--border)", background: "var(--bg)" }}>
          <JiraForm pid={pid} view={v} onSaved={(n) => r.setData(n)} onRemoved={() => void r.reload()} />
          {v.connected && (
            <section className="jr-sec" aria-label="Statuses and reviewers" style={{ display: "flex", flexDirection: "column", gap: 12, paddingTop: 16, borderTop: "1px solid var(--border)" }}>
              <h3 className="ss-h3">Statuses and reviewers</h3>
              <Mapping key={v.settings.base_url} pid={pid} view={v} onSaved={(n) => r.setData(n)} />
              <p className="ss-meta" style={{ margin: 0 }}>Agents can read tickets themselves with the optional Jira MCP server (mcp-atlassian): Tools (MCP) › Catalog{v.mcp_server ? ` — added as ${v.mcp_server}` : ""}.</p>
            </section>
          )}
        </div>
      )}
    </article>
  );
}

/** The Jira section of Connections: the current project's card first. */
export function JiraSection() {
  const { projects, pid } = useApp();
  const ordered = [...projects].sort((a, b) => (a.id === pid ? -1 : b.id === pid ? 1 : 0));
  return (
    <section className="ss-sec" aria-labelledby="c-jira" data-testid="jira">
      <div>
        <h2 id="c-jira" className="ss-h2 ss-title-row">Jira <span className="ss-tag run">per project</span></h2>
        <p className="ss-sub">Per project: where keel reads your tickets, the statuses it moves them to, and who reviews. Without it, tasks stay in keel.</p>
      </div>
      {ordered.length ? ordered.map((p) => <JiraCard key={p.id} pid={p.id} name={p.name} current={p.id === pid} />)
        : <div className="ss-card"><EmptyState title="No project yet">Add a repo on All projects, then connect its Jira here.</EmptyState></div>}
    </section>
  );
}

/** v0.5.0 Tools › Catalog: optional servers keel fills from this project's settings (Jira → mcp-atlassian). They start
 *  turned off. */
export function JiraCatalog({ pid, onAdded }: { pid: string; onAdded: () => void }) {
  const { toast } = useApp();
  const c = useLoad(`catalog:${pid}`, () => jiraApi.catalog(pid), { live: false });
  const [busy, setBusy] = useState<string | null>(null);
  const add = async (id: string) => {
    setBusy(id);
    try {
      const s = await jiraApi.addFromCatalog(pid, id);
      toast(`${s.name} added, turned off. Turn it on, add it to Settings › MCP servers, then pick its agents.`);
      onAdded();
      await c.reload();
    } catch (e) {
      toast(errorParts(e).message);
    } finally {
      setBusy(null);
    }
  };
  return (
    <Section title="Catalog" sub="Optional servers keel sets up from this project's settings. They are added turned off.">
      {c.error ? <ErrorBox error={c.error} onRetry={() => void c.reload()} /> : !c.data ? <div className="panel"><Skeleton lines={2} label="Loading the catalog" /></div> : (
        <div className="panel tl-cat" data-testid="mcp-catalog">
          {c.data.map((e) => (
            <div key={e.id} className="tl-cat-item">
              <div className="tl-cat-id">
                <span className="row" style={{ gap: 6 }}><b>{e.name}</b><span className="tag">{e.license}</span>
                  {e.added && <Pill tone="ok">added</Pill>}</span>
                <span className="sub">{e.about}</span>
                <span className="mono sub">{e.command} · <a href={e.url} target="_blank" rel="noreferrer">source ↗</a></span>
                {!e.ready && e.why && <span className="hint">{e.why}</span>}
                {e.added && <span className="hint">Added as <b className="mono">{e.server}</b>: turn it on above, add it to Settings › MCP servers, then tick the agents below.</span>}
              </div>
              <button className="btn sm" type="button" disabled={!e.ready || busy === e.id} onClick={() => void add(e.id)}>
                {busy === e.id ? "Adding…" : e.added ? "Refresh from settings" : "Add (turned off)"}
              </button>
            </div>
          ))}
        </div>
      )}
    </Section>
  );
}
