// keel 0.18.65 Settings › Review: the reviewers (how many, focus, model, agent), the lenses (on, reviewer, a new one),
// the checker and the fix, the last review's model, the text the Review page shows, and Back to keel's default.

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { App } from "../App";
import { findText, slug } from "../pages/settings/reviewSetup";
import { db, server } from "./setup";

const SONNET = { provider: "claude", mode: "subscription", model: "sonnet" };
const OPUS_HIGH = { ...SONNET, model: "opus", effort: "high" };

function viewOf(reviewers: { name: string; focus: string; lenses: string[] }[], extra: Record<string, unknown> = {}) {
  const revs = reviewers.map((r) => ({ model: "default", effort: null, agent: null, ...r }));
  const owner = (n: string) => {
    const i = revs.findIndex((r) => r.lenses.includes(n));
    return i < 0 ? null : "ABCD"[i];
  };
  const lens = (name: string, title: string, source = "keel") => ({
    name, title, source, description: `${title} in short`, checklist: "- a check",
    path: source === "keel" ? `content/review-lenses/${name}.md` : `.keel/lenses/${name}.md`, reviewer: owner(name),
  });
  return {
    configured: true,
    stored: {},
    config: {
      reviewers: revs,
      checker: { model: "stronger", effort: null, should_fix: true },
      fix: { flow: "small", model: "flow", run_mode: null, one_flow_per_file: false },
      final: { model: "stronger", effort: null },
      drop_correctness: false,
      depth: (extra.depth as string) ?? "standard",
      find_runs: (extra.runs as string) ?? "classic",
    },
    defaults: {},
    lenses: [lens("data-migration", "Data migration and backfill"), lens("config-secrets", "Secrets and config"),
      lens("silent-failure", "Silent failure"), ...((extra.own as string[]) ?? []).map((n) => lens(n, "Money rounding", "project"))],
    missing: [],
    uses: { reviewers: revs.map(() => SONNET), checker: OPUS_HIGH, final: OPUS_HIGH, fix: null },
    models: { default: SONNET, reviewer: SONNET },
    find_text: extra.runs === "flow" ? "The review flow (Standard, ~60k tokens) reads the change with your project's rules." : findText(revs),
    ship_lenses: ["correctness", "security", "performance", "consumers-config"],
    ship_lenses_from: "keel's default",
    limits: { reviewers: 4, efforts: ["low", "medium", "high"], fix_flows: ["quick", "small", "change", "ask"], run_modes: ["manual", "important", "auto"],
      depths: ["quick", "standard", "full"] },
    depths: {
      quick: { title: "Quick", tokens: "~20k tokens", time: "1–2 min", what: "One reviewer." },
      standard: { title: "Standard", tokens: "~80k tokens", time: "4–6 min", what: "One reviewer per area." },
      full: { title: "Full", tokens: "~250k tokens", time: "10–15 min", what: "Every lens that fits." },
    },
    standards: { rules: ["AGENTS.md", ".cursor/rules/naming.mdc"], lenses: ["money-rounding"], stack: ["python"] },
    agents: [{ id: "branch-reviewer", label: "Branch reviewer", custom: false, keel: true },
      { id: "implementer", label: "Implementer", custom: false, keel: true },
      { id: "money-reviewer", label: "Money reviewer", custom: true, keel: false }],
  };
}

const TWO = [
  { name: "correctness and security", focus: "logic, edge cases", lenses: ["data-migration"] },
  { name: "tests, the description and design", focus: "would the tests fail", lenses: ["config-secrets"] },
];


/** The page disables its controls while a save is on its way (#305): wait until this one takes a click again. */
const enabled = <T extends HTMLElement>(get: () => T) =>
  waitFor(() => {
    const el = get();
    expect(el).toBeEnabled();
    return el;
  });
describe("Settings › Review", () => {
  it("0.18.74 shows the project's Code Review threads settings (moved from General)", async () => {
    db.plugins.review = true;
    server.use(
      http.get("/api/projects/:pid/review-setup", () => HttpResponse.json(viewOf(TWO, { runs: "flow" }))),
      http.get("/api/projects/:pid/review/settings", () => HttpResponse.json({
        defaults: {}, general: {}, overrides: {}, agents: ["pr-reviewer"], workflows: [{ id: "small", name: "small" }],
        models: [], limits: { buttons: 6, label: 30, min_cap: 200, max_cap: 1000000, placeholders: ["diff"] },
        effective: { judge_mode: "quick", judge_agent: "pr-reviewer", judge_model: null, judge_effort: "low",
          judge_token_cap: 25000, judge_allow_harder: true, judge_workflow: "review", address_workflow: "small",
          thread_buttons: [] },
      })),
    );
    location.hash = "#/settings/review";
    render(<App />);
    expect(await screen.findByRole("heading", { level: 2, name: "Code Review threads" })).toBeInTheDocument();
    expect(await screen.findByLabelText("How keel checks")).toBeInTheDocument();
  });

  it("0.20.1 keel's defaults for every project are here, not on General; #101 no 'who fixes a finding' (a keel flow does)", async () => {
    db.plugins.review = true;
    const put: Record<string, unknown>[] = [];
    let threads = 0;
    server.use(
      http.get("/api/projects/:pid/review-setup", () => HttpResponse.json(viewOf(TWO, { runs: "flow" }))),
      http.put("/api/projects/:pid/settings", async ({ request }) => {
        put.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({});
      }),
      http.put("/api/settings/general", async ({ request }) => {
        put.push({ general: await request.json() });
        return HttpResponse.json({});
      }),
      http.get("/api/review/settings", () => {
        threads += 1;
        return HttpResponse.json({
          defaults: {}, general: {}, overrides: {}, agents: ["pr-reviewer"], workflows: [{ id: "small", name: "small" }],
          models: [], limits: { buttons: 6, label: 30, min_cap: 200, max_cap: 1000000, placeholders: ["diff"] },
          effective: { judge_mode: "quick", judge_agent: "pr-reviewer", judge_model: null, judge_effort: "low",
            judge_token_cap: 25000, judge_allow_harder: true, judge_workflow: "review", address_workflow: "small", thread_buttons: [] },
        });
      }),
      http.get("/api/projects/:pid/review/settings", () => HttpResponse.json({
        defaults: {}, general: {}, overrides: {}, agents: ["pr-reviewer"], workflows: [{ id: "small", name: "small" }],
        models: [], limits: { buttons: 6, label: 30, min_cap: 200, max_cap: 1000000, placeholders: ["diff"] },
        effective: { judge_mode: "quick", judge_agent: "pr-reviewer", judge_model: null, judge_effort: "low",
          judge_token_cap: 25000, judge_allow_harder: true, judge_workflow: "review", address_workflow: "small", thread_buttons: [] },
      })),
    );
    location.hash = "#/settings/review";
    render(<App />);
    expect(await screen.findByRole("heading", { level: 2, name: "Checking and fixing a finding" })).toBeInTheDocument();
    expect(screen.queryByRole("combobox", { name: /Who fixes a finding/ })).toBeNull();
    expect(threads).toBe(0);                                   // keel's defaults are folded until you open them
    await userEvent.click(screen.getByText("keel's defaults for every project"));
    await waitFor(() => expect(threads).toBe(1));
    expect(screen.queryByRole("combobox", { name: /Who fixes a finding/ })).toBeNull();
    expect(put).toEqual([]);                                   // nothing sends fix_runs (the api answers 400 now)
  });

  it("0.18.67 runs one review flow at the depth you pick, and shows the standards every reviewer reads first", async () => {
    let current = viewOf(TWO, { runs: "flow" });
    const saved: Record<string, unknown>[] = [];
    server.use(
      http.get("/api/projects/:pid/review-setup", () => HttpResponse.json(current)),
      http.put("/api/projects/:pid/review-setup", async ({ request }) => {
        const patch = (await request.json()) as Record<string, unknown>;
        saved.push(patch);
        current = viewOf(TWO, { runs: (patch.find_runs as string) ?? current.config.find_runs, depth: (patch.depth as string) ?? current.config.depth });
        return HttpResponse.json(current);
      }),
    );
    location.hash = "#/settings/review";
    render(<App />);
    expect(await screen.findByRole("heading", { level: 1, name: "Review" })).toBeInTheDocument();
    expect(await screen.findByRole("radio", { name: /The review flow/ })).toBeChecked();
    // the flow has no reviewer count: the classic reviewers show only when Find problems runs them
    expect(screen.queryByRole("radiogroup", { name: "Number of reviewers" })).toBeNull();
    expect(screen.getByTestId("rv-find-text")).toHaveTextContent(/^The review flow \(Standard/);   // the flow's text, not the reviewers
    const depth = screen.getByRole("radiogroup", { name: "Review depth" });
    expect(within(depth).getByRole("radio", { name: /Standard/ })).toHaveAttribute("aria-checked", "true");
    expect(within(depth).getByRole("radio", { name: /Quick/ })).toHaveTextContent("~20k tokens · 1–2 min");
    const std = screen.getByRole("group", { name: "Your standards" });
    expect(std).toHaveTextContent("AGENTS.md · .cursor/rules/naming.mdc");
    expect(std).toHaveTextContent("money-rounding");
    await userEvent.click(within(depth).getByRole("radio", { name: /Full/ }));
    await waitFor(() => expect(saved.at(-1)).toEqual({ depth: "full" }));
    await waitFor(() => expect(within(depth).getByRole("radio", { name: /Full/ })).toHaveAttribute("aria-checked", "true"));
    await userEvent.click(screen.getByRole("radio", { name: /Classic/ }));
    await waitFor(() => expect(saved.at(-1)).toEqual({ find_runs: "classic" }));
    expect(await screen.findByRole("radiogroup", { name: "Number of reviewers" })).toBeInTheDocument();
    // 0.19.0 one session reviews (keel's default); #101 in keel's own harness, no coding-agent app named
    const one = screen.getByRole("radio", { name: /One session \(keel's harness\)/ });
    expect(one.closest("label")).not.toHaveTextContent(/Claude Code|Codex|Copilot CLI|OpenCode|coding harness/);
    await userEvent.click(one);
    await waitFor(() => expect(saved.at(-1)).toEqual({ find_runs: "harness" }));
    await waitFor(() => expect(screen.getByRole("radio", { name: /One session \(keel's harness\)/ })).toBeChecked());
  });

  it("changes the number of reviewers, puts a lens on a reviewer, adds a lens and goes back to keel's default", async () => {
    let current = viewOf(TWO);
    const saved: Record<string, unknown>[] = [];
    const lensBodies: Record<string, unknown>[] = [];
    server.use(
      http.get("/api/projects/:pid/review-setup", () => HttpResponse.json(current)),
      http.put("/api/projects/:pid/review-setup", async ({ request }) => {
        const patch = (await request.json()) as Record<string, unknown>;
        saved.push(patch);
        if (patch.reset) current = viewOf(TWO);
        else if (patch.reviewers) current = viewOf(patch.reviewers as typeof TWO);
        return HttpResponse.json(current);
      }),
      http.post("/api/projects/:pid/review-setup/lenses", async ({ request }) => {
        const b = (await request.json()) as Record<string, unknown>;
        lensBodies.push(b);
        const revs = current.config.reviewers.map((r, i) => ({ ...r, lenses: i === 2 ? [...r.lenses, "money-rounding"] : r.lenses }));
        current = viewOf(revs, { own: ["money-rounding"] });
        return HttpResponse.json({ lens: { name: "money-rounding", path: ".keel/lenses/money-rounding.md" }, view: current });
      }),
    );
    location.hash = "#/settings/review";
    render(<App />);
    expect(await screen.findByRole("heading", { level: 1, name: "Review" })).toBeInTheDocument();
    // the heading shows before the review setup loads: wait for its controls (#305)
    const count = await screen.findByRole("radiogroup", { name: "Number of reviewers" });
    expect(within(count).getByRole("radio", { name: "2" })).toHaveAttribute("aria-checked", "true");
    expect(screen.getByTestId("rv-find-text")).toHaveTextContent(
      "Two keel reviewers read the change (A: correctness and security, B: tests, the description and design).",
    );
    // the models it really uses: the reviewers keep the project's, the checker and the last review get a stronger one
    expect(screen.getByTestId("rv-model-A-uses")).toHaveTextContent("uses claude · sonnet");
    expect(screen.getByTestId("rv-checker-uses")).toHaveTextContent("project default (sonnet) → uses claude · opus · high");
    expect(screen.getByTestId("rv-final-line")).toHaveTextContent("project default (sonnet) → the final review uses claude · opus · high");

    await userEvent.click(within(count).getByRole("radio", { name: "3" }));
    await waitFor(() => expect((saved.at(-1)!.reviewers as unknown[]).length).toBe(3));
    expect(await screen.findByRole("group", { name: "Reviewer C" })).toBeInTheDocument();
    expect(screen.getByTestId("rv-find-text")).toHaveTextContent("Three keel reviewers read the change (A: correctness and security, B: tests, the description and design, C: your own reviewer).");

    // a lens on, on reviewer B
    await userEvent.click(await enabled(() => screen.getByRole("checkbox", { name: "Silent failure on" })));
    await waitFor(() => expect((saved.at(-1)!.reviewers as { lenses: string[] }[])[0].lenses).toContain("silent-failure"));
    await userEvent.selectOptions(await enabled(() => screen.getByRole("combobox", { name: "Reviewer for Silent failure" })), "B");
    await waitFor(() => expect((saved.at(-1)!.reviewers as { lenses: string[] }[])[1].lenses).toContain("silent-failure"));

    // a new lens: a file of the project, on reviewer C
    await userEvent.click(screen.getByRole("button", { name: "+ New lens" }));
    const form = screen.getByRole("region", { name: "New lens" });
    await userEvent.type(within(form).getByRole("textbox", { name: "Name" }), "Money rounding");
    expect(form).toHaveTextContent("Saved as .keel/lenses/money-rounding.md in the project");
    await userEvent.type(within(form).getByRole("textbox", { name: /Checklist/ }), "- cents as integers");
    await userEvent.click(within(form).getByRole("button", { name: "Save lens" }));
    await waitFor(() => expect(lensBodies).toHaveLength(1));
    expect(lensBodies[0]).toMatchObject({ title: "Money rounding", reviewer: "C", checklist: "- cents as integers" });
    expect(await screen.findByText(".keel/lenses/money-rounding.md")).toBeInTheDocument();

    // the fix: ask each time
    await userEvent.click(await enabled(() => screen.getByRole("radio", { name: /ask me each time/ })));
    await waitFor(() => expect(saved.at(-1)).toMatchObject({ fix: { flow: "ask" } }));

    await userEvent.click(await enabled(() => screen.getByRole("button", { name: "Back to keel's default" })));
    await waitFor(() => expect(saved.at(-1)).toEqual({ reset: true }));
    await waitFor(() => expect(within(count).getByRole("radio", { name: "2" })).toHaveAttribute("aria-checked", "true"));
  });

  it("0.20.0 the Goldfish reviewers button keeps the first reviewer and adds the three EGM lenses on the classic run", async () => {
    const own = ["egm-zoom-out", "egm-design", "egm-codebase-details"];
    let current = viewOf(TWO, { runs: "harness", own });
    const saved: Record<string, unknown>[] = [];
    server.use(
      http.get("/api/projects/:pid/review-setup", () => HttpResponse.json(current)),
      http.put("/api/projects/:pid/review-setup", async ({ request }) => {
        const patch = (await request.json()) as Record<string, unknown>;
        saved.push(patch);
        current = viewOf(patch.reviewers as typeof TWO, { runs: patch.find_runs as string, own });
        return HttpResponse.json(current);
      }),
    );
    location.hash = "#/settings/review";
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: "Goldfish reviewers" }));
    await waitFor(() => expect(saved).toHaveLength(1));
    expect(saved[0].find_runs).toBe("classic");
    const revs = saved[0].reviewers as { name: string; lenses: string[] }[];
    expect(revs.map((r) => r.name)).toEqual(["correctness and security", "Zoom out", "Design critic", "Codebase details"]);
    expect(revs[0].lenses).toEqual(["data-migration"]);
    expect(revs.slice(1).map((r) => r.lenses)).toEqual([["egm-zoom-out"], ["egm-design"], ["egm-codebase-details"]]);
  });

  it("names a lens file from its title and words the Review page's text by the count", () => {
    expect(slug("Money rounding!")).toBe("money-rounding");
    expect(slug("../../etc")).toBe("etc");
    expect(findText([{ name: "everything" }])).toMatch(/^One keel reviewer reads the change \(A: everything\)\./);
  });
});
