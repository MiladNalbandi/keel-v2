// #267 the answers only a person gives to a flow's connection question (docs/plans/flow-connection.md 4.5): run one step
// (or the goldfish review) on an API connection the question lists, or move the flow to another connected session.
// keel's own screens send them with this visit's one-time id (payload.wait); the engine checks the person, the id and
// the target again before it takes any key.

import { useId, useState } from "react";
import type { ConnectionTarget } from "../api";
import { useSessions } from "./Session";

export type ConnectionAsk = {
  person_choices?: ("switch" | "move")[] | null;
  targets?: ConnectionTarget[] | null;
  /** the session the flow is bound to (a move goes to another one) */
  session?: string | null;
  wait?: string | null;
  id?: string | null;
};

/** The payload of a person's switch or move: the engine wants the choice, its target and this visit's id. */
export function connectionPayload(ask: ConnectionAsk, choice: "switch" | "move", target: string): Record<string, unknown> {
  return {
    choice, ...(choice === "switch" ? { switch_to: target } : { move_to: target }),
    ...(ask.wait ? { wait: ask.wait } : {}), ...(ask.id ? { question_id: ask.id } : {}),
  };
}

export function ConnectionPick({ ask, pid, busy, goldfish, onSend }: {
  ask: ConnectionAsk; pid: string; busy: boolean;
  /** the question is where the goldfish review runs (its words differ) */
  goldfish?: boolean;
  onSend: (payload: Record<string, unknown>, label: string) => void;
}) {
  const id = useId();
  const choices = ask.person_choices ?? [];
  const targets = ask.targets ?? [];
  const sessions = useSessions(choices.includes("move") && pid ? pid : null);
  // the sessions a flow may move to: connected, not this one, and able to prove who they are (the engine refuses others)
  const others = (sessions.data?.sessions ?? []).filter((x) => x.connected && x.bindable !== false && x.id !== ask.session);
  const [to, setTo] = useState("");
  const [moveTo, setMoveTo] = useState("");
  const target = to || targets[0]?.name || "";
  const session = moveTo || others[0]?.id || "";
  const runLabel = goldfish ? "Run the goldfish review there" : "Run this step there";
  return (
    <div className="conn-pick" data-testid="conn-pick" aria-label="Only you choose another connection">
      {choices.includes("switch") && (targets.length ? (
        <div className="row">
          <label htmlFor={`${id}-to`}>{goldfish ? "Run the goldfish review on" : "Run this one step on"}</label>
          <select id={`${id}-to`} value={target} onChange={(e) => setTo(e.target.value)} disabled={busy}>
            {targets.map((t) => <option key={t.name} value={t.name}>{t.label}</option>)}
          </select>
          <button type="button" className="btn warn" disabled={busy || !target}
            onClick={() => onSend(connectionPayload(ask, "switch", target), `${runLabel}: ${targets.find((t) => t.name === target)?.label ?? target}`)}>
            {runLabel}</button>
        </div>
      ) : <p className="sub" data-testid="conn-pick-none">No API connection is set up, so this cannot run elsewhere: add one in Settings › Models &amp; keys.</p>)}
      {choices.includes("move") && (others.length ? (
        <div className="row">
          <label htmlFor={`${id}-move`}>Move this flow to</label>
          <select id={`${id}-move`} value={session} onChange={(e) => setMoveTo(e.target.value)} disabled={busy}>
            {others.map((x) => <option key={x.id} value={x.id}>{x.client}{x.folder ? ` · ${x.folder}` : ""} ({x.id.slice(0, 8)})</option>)}
          </select>
          <button type="button" className="btn" disabled={busy || !session}
            onClick={() => onSend(connectionPayload(ask, "move", session), "Move the flow to another session")}>Move it</button>
        </div>
      ) : null)}
      <p className="sub">Only you can choose this (not a connected session or an agent). Tokens of that connection are used.</p>
    </div>
  );
}
