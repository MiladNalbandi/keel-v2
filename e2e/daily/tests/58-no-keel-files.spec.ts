// J31 (#246 phase 4e, plan criterion 1) keel changes nothing in a new project but the work. A new git project with one
// commit is added, init runs, then a quick flow to its end, on the fake model. Afterwards the project folder has no
// .keel and no .codegraph, .git/info/exclude and .git/config are as before (git's own worktree/branch lines aside), and
// every other new or changed path is in the flow's commits. keel's files are in its storage.
// J32 (criterion 5) a project with a .keel folder from before keeps it: it is legacy, reads its .keel and runs a flow.
// (The move question is asked at start; "no" being remembered across a restart is in the api's StorageMoveApiTest.)
import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, readdirSync, statSync, writeFileSync } from "node:fs";
import { join, relative } from "node:path";
import { expect, test } from "@playwright/test";
import { WORK, api, driveFlow, startFlow, until, useFakeModel } from "../lib/keel";

function git(root: string, ...a: string[]): string {
  return execFileSync("git", ["-C", root, "-c", "user.name=e2e", "-c", "user.email=e2e@example.com", ...a]).toString();
}

function newRepo(name: string, files: Record<string, string>): string {
  const root = join(WORK, "storage-journeys", name);
  for (const [rel, text] of Object.entries(files)) {
    mkdirSync(join(root, rel, ".."), { recursive: true });
    writeFileSync(join(root, rel), text);
  }
  git(root, "init", "-q", "-b", "main");
  git(root, "add", "-A");
  git(root, "commit", "-qm", "first");
  return root;
}

/** Every file of the working tree (without .git), with its size and time: what keel may not have touched. */
function snapshot(root: string): Map<string, string> {
  const out = new Map<string, string>();
  const walk = (dir: string) => {
    for (const name of readdirSync(dir)) {
      if (dir === root && name === ".git") continue;
      const p = join(dir, name);
      const st = statSync(p);
      if (st.isDirectory()) walk(p);
      else out.set(relative(root, p), `${st.size}:${st.mtimeMs}`);
    }
  };
  walk(root);
  return out;
}

function changed(before: Map<string, string>, after: Map<string, string>): string[] {
  const keys = new Set([...before.keys(), ...after.keys()]);
  return [...keys].filter((k) => before.get(k) !== after.get(k)).sort();
}

/** .git/config without the sections git itself adds for worktrees and branches. */
function gitConfig(root: string): string {
  return readFileSync(join(root, ".git", "config"), "utf8")
    .split(/(?=^\[)/m)
    .filter((s) => !/^\[(branch|worktree|remote) /.test(s))
    .join("");
}

async function finish(pid: string, workflow: string, title: string, extra: Record<string, unknown> = {}) {
  const tid = await startFlow(pid, workflow, title, extra);
  const res = await driveFlow(pid, tid, { waitMs: 300_000 });
  return { tid, res };
}

test.describe("J31/J32 where keel keeps a project's files", () => {
  test("J31 a new project: init and a quick flow change nothing but the flow's commits", async ({}, info) => {
    test.setTimeout(10 * 60_000);
    await useFakeModel();
    const root = newRepo("clean", {
      "README.md": "# clean\n",
      ".gitignore": "build/\n",
      "app.py": "def add(a, b):\n    return a + b\n",
    });
    const start = git(root, "rev-parse", "HEAD").trim();
    const before = snapshot(root);
    const exclude = readFileSync(join(root, ".git", "info", "exclude"), "utf8");
    const config = gitConfig(root);

    const p = await api("POST", "/projects", { root });
    expect(p.storage).toBe("store");
    expect(p.store).toContain(`/projects/${p.id}`);

    const init = await finish(p.id, "init", "Set keel up");
    info.annotations.push({ type: "init", description: `${init.res.stoppedBecause} (${init.res.status})` });
    expect(init.res.stoppedBecause, "init must not fail on the fake model").not.toBe("failed");
    const configured = await until("init wrote the config (into keel's storage)", async () =>
      (await api("GET", `/projects/${p.id}`)).configured ? true : null, 30_000, 1000).catch(() => false);
    expect(configured, `init wrote the config (init ended: ${init.res.stoppedBecause}, ${init.res.status}; gates: ${init.res.gates.join(" | ")})`).toBe(true);

    const flow = await finish(p.id, "quick", "Say hello in the README", { request: "Add a line 'Hello' to README.md." });
    info.annotations.push({ type: "quick", description: `${flow.res.stoppedBecause} (${flow.res.status})` });
    expect(flow.res.stoppedBecause, "the quick flow must not fail on the fake model").not.toBe("failed");

    // only paths in the flow's commits (on any branch keel made) or ignored by the project's .gitignore changed
    const commits = git(root, "log", "--all", "--name-only", "--format=", "--not", start)
      .split("\n").map((l) => l.trim()).filter(Boolean);
    const ignored = (path: string) => {
      try {
        git(root, "check-ignore", "-q", "--no-index", path);
        return true;
      } catch {
        return false;
      }
    };
    const extra = changed(before, snapshot(root)).filter((f) => !commits.includes(f) && !ignored(f));
    expect(extra, "files keel changed or added that are not the work").toEqual([]);
    expect(existsSync(join(root, ".keel"))).toBe(false);
    expect(existsSync(join(root, ".codegraph"))).toBe(false);
    expect(readFileSync(join(root, ".git", "info", "exclude"), "utf8")).toBe(exclude);
    expect(gitConfig(root)).toBe(config);
  });

  test("J32 a project with a .keel from before stays legacy and runs a flow", async () => {
    test.setTimeout(5 * 60_000);
    await useFakeModel();
    const root = newRepo("old", { "README.md": "# old\n" });
    mkdirSync(join(root, ".keel"), { recursive: true });
    writeFileSync(join(root, ".keel", "config.yml"), "commands:\n  test: \"true\"\n");
    const p = await api("POST", "/projects", { root });
    expect(p.storage).toBe("legacy");
    expect(p.store).toBeNull();
    expect((await api("GET", `/projects/${p.id}`)).configured).toBe(true); // reads its own .keel/config.yml

    // keel asks at start; a project added while it runs gets the same question from Settings' Move. Here: the
    // question, then "deny", and no new question after
    const asked = await api("GET", `/approvals?status=waiting&project=${encodeURIComponent(p.id)}`);
    for (const a of asked as { id: string; kind: string }[]) {
      if (a.kind === "storage-move") await api("POST", `/approvals/${a.id}/decide`, { decision: "deny", why: "" });
    }
    const flow = await finish(p.id, "quick", "Old project still works", { request: "Add a line 'Hi' to README.md." });
    expect(flow.res.stoppedBecause).not.toBe("failed");
    expect(readFileSync(join(root, ".keel", "config.yml"), "utf8")).toContain("commands:");
    expect((await api("GET", `/projects/${p.id}`)).storage).toBe("legacy");
    await until("no move question", async () => {
      const list = (await api("GET", `/approvals?status=waiting&project=${encodeURIComponent(p.id)}`)) as { kind: string }[];
      return list.every((a) => a.kind !== "storage-move") ? true : null;
    }, 10_000, 1000);
  });
});
