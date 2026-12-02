/**
 * Where "Open the spec" opens a flow's spec (#246). A project whose files keel keeps in its own storage has no
 * `.keel/specs/` in the project folder, and with keel in Docker the editor cannot reach keel's storage at all: then
 * the spec's text comes from keel (GET /api/threads/{tid}/document) and opens in a read-only tab.
 *
 *   { file: rel }   the file in the project folder (the flow's spec path, else the one named after the title)
 *   { keel: true }  the flow has a spec, but not in the project folder: ask keel for its text
 *   undefined       no spec to open
 */
export type SpecSource = { file: string } | { keel: true } | undefined;

export function slugOf(title: string): string {
  return title
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
}

/** A relative path that stays in the project: not absolute (/x, C:\x, \\server), no `..` part (/ or \). */
export function inProject(rel: string): boolean {
  if (/^([a-zA-Z]:|[\\/])/.test(rel)) return false;
  return !rel.split(/[\\/]/).includes("..");
}

export function specSource(
  title: string,
  threadSpec: string | null | undefined,
  exists: (rel: string) => boolean,
): SpecSource {
  const spec = (threadSpec ?? "").trim();
  if (spec && inProject(spec) && exists(spec)) return { file: spec };
  const slug = slugOf(title);
  const guess = slug ? `.keel/specs/${slug}.md` : "";
  if (guess && exists(guess)) return { file: guess };
  return spec ? { keel: true } : undefined;
}
