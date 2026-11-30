// Turn engine events into one short line for the Events panels.

import type { EngineEvent } from "../api";

const str = (v: unknown) => (v === undefined || v === null ? "" : String(v));

export function eventLine(ev: EngineEvent): { k: string; text: string } {
  const d = ev.data ?? {};
  switch (ev.type) {
    // 0.18.64 note: how far the base is behind each remote, and a fetch that failed
    case "thread.started": return { k: "flow", text: (d.via === "mcp" ? "flow started via MCP" : d.via === "tui" ? "flow started via keel TUI" : d.via === "xal" ? "flow started via xal" : "flow started") + (d.note ? ` · ${str(d.note)}` : "") };
    case "step.started": return { k: "phase", text: `${ev.step ?? "step"} started` };
    case "step.finished": return { k: "phase", text: `${ev.step ?? "step"} finished${d.status ? " · " + str(d.status) : ""}` };
    case "helper.started":
    case "code.started": return { k: "agent", text: `▶ ${str(d.name) || "code step"} (keel runs it, no model)` };
    case "code.finished": return { k: "agent", text: `${str(d.status) === "failed" ? "✗" : "✓"} code step ${str(d.status)}` };
    case "agent.started": return { k: "agent", text: `${str(d.agent)} start${d.model ? " · " + providerWords(d.connection ? str(d.provider) : "", str(d.provider)) + " " + str(d.model) : ""}${d.ac ? " · " + str(d.ac) : ""}${connectionWords(d)}` };
    case "helper.finished":
    case "agent.finished": return { k: "agent", text: `${str(d.agent) || "agent"} stop · ${str(d.status)}${d.result && typeof d.result === "string" ? " · " + d.result : ""}` };
    case "agent.step": return { k: str(d.kind) || "step", text: str(d.text).slice(0, 140) };
    case "gate.waiting": return { k: "gate", text: `${str(d.title) || "gate"} waits for you` };
    case "gate.decided": return { k: "gate", text: `${ev.step ?? "gate"} ${str(d.decision) === "reject" ? "sent back" : "approved"}${d.why ? ` — "${str(d.why)}"` : ""}` };
    case "budget.warn": return { k: "budget", text: str(d.text) || "flow is near its cap" };
    case "budget.stop": return { k: "budget", text: str(d.text) || "cap reached — flow paused" };
    case "guard.refused": return { k: "guard", text: `refused: ${str(d.text) || str(d.path) || "a write the phase does not allow"}` };
    case "helper.permission": return { k: "gate", text: `KeelBot asks to run: ${str(d.command).slice(0, 120)}` };
    case "helper.permission.answered": return { k: "gate", text: `KeelBot's command ${str(d.decision) === "deny" ? "refused" : "allowed"}${d.why ? ` — "${str(d.why)}"` : ""}` };
    case "helper.commit": return { k: "commit", text: `KeelBot's change committed: ${str(d.message)}` };
    case "mcp.call": return { k: "mcp", text: `via MCP · ${str(d.client) || "a client"}: ${str(d.tool) || "a tool"}${d.ok === false ? " (refused)" : ""}` };
    // keel TUI (cli/): the person's command in the terminal (api McpAudit, X-Keel-Via: tui)
    case "tui.call": return { k: "tui", text: `via keel TUI · ${str(d.tool) || "a command"}${d.ok === false ? " (refused)" : ""}` };
    // the xal client (clients/xal): the same, X-Keel-Via: xal
    case "xal.call": return { k: "tui", text: `via xal · ${str(d.tool) || "a command"}${d.ok === false ? " (refused)" : ""}` };
    case "thread.done": return { k: "flow", text: "flow done" };
    case "thread.failed": return { k: "flow", text: `flow failed${d.error ? ": " + str(d.error) : ""}` };
    default: return { k: "event", text: ev.type };
  }
}

/** #267 the provider in words on a flow that runs on one connection ("Anthropic"); an older event keeps its id */
const PROVIDERS: Record<string, string> = { claude: "Anthropic", codex: "OpenAI", copilot: "GitHub Copilot", vertex: "Vertex AI", local: "Local", fake: "Fake model" };
function providerWords(p: string, raw: string): string {
  return p ? PROVIDERS[p] ?? p : raw;
}

/** #267 what an agent.started says about its connection: a person's switch for this step, or the agent's own model that
 *  the flow's connection replaced */
function connectionWords(d: Record<string, unknown>): string {
  if (d.switched_to) return ` · on ${str(d.switched_to)} (${str(d.switched_by) || "a person"} chose it; this flow runs on ${str(d.connection)})`;
  if (d.pinned_from) return ` (its own model ${str(d.pinned_from)} is on another connection)`;
  return "";
}
