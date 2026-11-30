-- #221 (docs/plans/mcp-fewer-oks.md 3.1) keel2 mcp's confirmation cards: the call's key (one card per call, a repeat
-- finds it), and single use of the person's allow on the row (used_at, set once by POST /api/plugins/asks/{id}/take,
-- and the MCP client that took it).
ALTER TABLE approvals ADD COLUMN ask_key TEXT;
ALTER TABLE approvals ADD COLUMN used_at TEXT;
ALTER TABLE approvals ADD COLUMN used_by TEXT;
CREATE INDEX approvals_ask_key ON approvals (project_id, ask_key);
