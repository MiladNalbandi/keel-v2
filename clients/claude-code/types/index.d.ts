// keel's Claude Code mod: the values it keeps in $.state (this session) and the shapes keel's MCP tools answer.

export type KeelRulesMode = 'normal' | 'safety-only'

/** One of the project's newest flows (keel_client_view). */
export type KeelFlow = {
  id: string | null
  workflow: string | null
  title: string | null
  status: string | null
  /** the step it is at */
  at: string | null
}

/** Something that waits for the person (keel's Inbox, keel_client_view). */
export type KeelWaiting = {
  thread_id: string | null
  /** the question's id: an answer to an older question is refused */
  id: string | null
  kind: string | null
  title: string | null
  /** a plain gate the pane may approve with one press; the rest is answered in keel's web page */
  simple: boolean
}

/** keel_client_view's answer: the project this session works in, or why there is none. */
export type KeelView = {
  project: { id: string; name: string; branch: string | null } | null
  why?: string
  rules_mode: KeelRulesMode
  flows: KeelFlow[]
  waiting: KeelWaiting[]
  waiting_total: number
  url: string
  inbox_url: string
  brief: string
}

/** keel_gate_check's answer. */
export type KeelVerdict = {
  decision: 'allow' | 'ask' | 'deny' | 'error'
  tier?: string | null
  rule?: string | null
  reason?: string | null
}

/** How the mod reaches keel: the MCP server's name, or why it cannot. */
export type KeelLink = { server: string | null; error: string | null }

declare module 'claude-code' {
  interface PluginState {
    keel: {
      view: KeelView | null
      link: KeelLink
      /** the brief the system prompt carries: fixed at the session's first view, so the prompt cache holds */
      brief: string | null
      bandHidden: boolean
      /** the guard's last word when it could not ask keel */
      guardNote: string | null
    }
  }
}
