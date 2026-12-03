// J30 (#246 phase 4d) keel's files out of the project, and the export switch. A project with its own .keel folder moves
// into keel's storage from Settings › General › Where these are saved (the old .keel stays until the Inbox's second
// yes). Then "Keep config and rules in the repo" writes only .keel/config.yml and .keel/rules/ into the project and keel
// reads them there; off copies them back and the Inbox asks before deleting them from the project.
import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type Locator, type Page } from "@playwright/test";
import { WORK, api, expectNoConsoleErrors, signIn, until, watchConsole } from "../lib/keel";

const OUT = process.env.KEEL_E2E_OUT || "report";

async function shot(page: Page, name: string, at: Locator) {
  for (const [w, h, tag] of [[1280, 900, "desktop"], [390, 844, "phone"]] as const) {
    await page.setViewportSize({ width: w, height: h });
    await page.waitForTimeout(400);
    await at.scrollIntoViewIfNeeded();
    await page.screenshot({ path: `${OUT}/${name}-${tag}.png`, fullPage: false });
  }
  await page.setViewportSize({ width: 1280, height: 900 });
}

/** A small git project with its own .keel (keel's files as before #246). */
function makeProject(): string {
  const root = join(WORK, "export-journey", "team");
  mkdirSync(join(root, ".keel", "rules"), { recursive: true });
  mkdirSync(join(root, ".keel", "specs"), { recursive: true });
  writeFileSync(join(root, "README.md"), "# team\n");
  writeFileSync(join(root, ".keel", "config.yml"), "commands:\n  test: make check\n");
  writeFileSync(join(root, ".keel", "rules", "team.yaml"), "id: team\n");
  writeFileSync(join(root, ".keel", "specs", "001-a.md"), "# A\n");
  const git = (...a: string[]) => execFileSync("git", ["-C", root, ...a], { stdio: "ignore" });
  git("init", "-q");
  git("-c", "user.name=e2e", "-c", "user.email=e2e@example.com", "add", "README.md");
  git("-c", "user.name=e2e", "-c", "user.email=e2e@example.com", "commit", "-qm", "first");
  return root;
}

async function waiting(pid: string, kind: string) {
  return until(`the Inbox question ${kind}`, async () => {
    const list = (await api("GET", `/approvals?status=waiting&project=${encodeURIComponent(pid)}`)) as { id: string; kind: string }[];
    return list.find((a) => a.kind === kind) ?? null;
  }, 30_000, 1000);
}

test.describe("J30 keel's files out of the project, and the export switch", () => {
  test("J30 move from Settings, delete the old .keel, export config and rules, and take them back", async ({ page }) => {
    test.setTimeout(5 * 60_000);
    const errors = watchConsole(page);
    const root = makeProject();
    const p = await api("POST", "/projects", { root });
    expect(p.storage).toBe("legacy");

    await signIn(page);
    await page.goto(`/#/settings/general/${p.id}`);
    await page.getByRole("button", { name: "Where these are saved" }).click();
    const move = page.getByTestId("move-to-storage");
    await move.scrollIntoViewIfNeeded();
    await shot(page, "j30-move", move);
    await move.click();
    const sw = page.getByTestId("export-switch");
    await expect(sw).toBeVisible({ timeout: 30_000 });
    expect((await api("GET", `/projects/${p.id}`)).storage).toBe("store");
    expect(existsSync(join(root, ".keel", "config.yml"))).toBe(true); // kept until the second yes

    const cleanup = await waiting(p.id, "storage-cleanup");
    await api("POST", `/approvals/${cleanup.id}/decide`, { decision: "delete", why: "" });
    expect(existsSync(join(root, ".keel"))).toBe(false);
    expect(readdirSync(root).sort()).toEqual([".git", "README.md"]);

    // export: only config and rules come back into the project, and keel reads them there
    await expect(sw).toHaveAttribute("aria-checked", "false");
    await sw.click();
    await expect(sw).toHaveAttribute("aria-checked", "true", { timeout: 30_000 });
    await shot(page, "j30-export-on", sw);
    expect((await api("GET", `/projects/${p.id}`)).storage).toBe("export");
    expect(readFileSync(join(root, ".keel", "config.yml"), "utf8")).toContain("make check");
    expect(readdirSync(join(root, ".keel")).sort()).toEqual(["config.yml", "rules"]);
    const status = execFileSync("git", ["-C", root, "status", "--porcelain"]).toString();
    expect(status).toContain(".keel/"); // not hidden from git: the team commits them

    // off: copied back into keel's storage; the Inbox asks before they leave the project
    await sw.click();
    await expect(sw).toHaveAttribute("aria-checked", "false", { timeout: 30_000 });
    expect(existsSync(join(root, ".keel", "config.yml"))).toBe(true);
    const unexport = await waiting(p.id, "storage-unexport");
    await api("POST", `/approvals/${unexport.id}/decide`, { decision: "delete", why: "" });
    expect(existsSync(join(root, ".keel"))).toBe(false);
    expect((await api("GET", `/projects/${p.id}`)).storage).toBe("store");
    await expectNoConsoleErrors(errors);
  });
});
