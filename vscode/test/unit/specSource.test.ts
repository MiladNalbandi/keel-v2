import { describe, expect, it } from "vitest";
import { specSource } from "../../src/logic/specSource";

describe("specSource (#246)", () => {
  const has = (...files: string[]) => (rel: string) => files.includes(rel);

  it("opens the flow's spec file when the project folder has it", () => {
    expect(specSource("Cart", ".keel/specs/001-cart.md", has(".keel/specs/001-cart.md"))).toEqual({
      file: ".keel/specs/001-cart.md",
    });
  });

  it("falls back to the file named after the title, as before", () => {
    expect(specSource("The Cart!", undefined, has(".keel/specs/the-cart.md"))).toEqual({ file: ".keel/specs/the-cart.md" });
  });

  it("asks keel for the text when the spec is not in the project folder (keel's own storage)", () => {
    expect(specSource("Cart", ".keel/specs/001-cart.md", has())).toEqual({ keel: true });
  });

  it("has nothing to open before the spec step", () => {
    expect(specSource("Cart", null, has())).toBeUndefined();
  });

  it("never opens a path outside the project", () => {
    expect(specSource("x", "../secret.md", has("../secret.md"))).toEqual({ keel: true });
    expect(specSource("x", "/etc/passwd", has("/etc/passwd"))).toEqual({ keel: true });
    expect(specSource("x", "C:\\secret.md", has("C:\\secret.md"))).toEqual({ keel: true });
    expect(specSource("x", "..\\secret.md", has("..\\secret.md"))).toEqual({ keel: true });
  });
});
