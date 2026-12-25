import { afterEach, describe, expect, it, vi } from "vitest";
import { isWebglAvailable, safePickIndex } from "../src/webgl.ts";

const originalDocument = (globalThis as { document?: unknown }).document;

afterEach(() => {
  if (originalDocument === undefined) {
    delete (globalThis as { document?: unknown }).document;
  } else {
    (globalThis as { document?: unknown }).document = originalDocument;
  }
});

function stubDocument(getContext: (type: string) => unknown) {
  (globalThis as { document?: unknown }).document = {
    createElement: () => ({ getContext }),
  };
}

describe("isWebglAvailable", () => {
  it("returns false when getContext yields null for every context type", () => {
    stubDocument(() => null);
    expect(isWebglAvailable()).toBe(false);
  });

  it("returns true when a webgl2 context is created", () => {
    const loseContext = vi.fn();
    stubDocument((type) =>
      type === "webgl2" ? { getExtension: () => ({ loseContext }) } : null,
    );
    expect(isWebglAvailable()).toBe(true);
    // The probe context is released so it does not compete with the real one.
    expect(loseContext).toHaveBeenCalled();
  });

  it("falls back to the webgl context when webgl2 is unavailable", () => {
    stubDocument((type) =>
      type === "webgl" ? { getExtension: () => null } : null,
    );
    expect(isWebglAvailable()).toBe(true);
  });

  it("returns false when context creation throws (e.g. sandboxed GPU)", () => {
    stubDocument(() => {
      throw new Error("Could not create a WebGL context");
    });
    expect(isWebglAvailable()).toBe(false);
  });

  it("returns false in a non-DOM environment", () => {
    delete (globalThis as { document?: unknown }).document;
    expect(isWebglAvailable()).toBe(false);
  });
});

describe("safePickIndex", () => {
  const opts = { x: 1, y: 2, radius: 8, layerIds: ["nodes"] };

  it("no-ops without calling pickObject when the deck is absent", () => {
    expect(safePickIndex(null, true, opts)).toBe(-1);
    expect(safePickIndex(undefined, true, opts)).toBe(-1);
  });

  it("no-ops without calling pickObject when WebGL is unavailable", () => {
    const pickObject = vi.fn(() => ({ index: 3 }));
    // A deck whose WebGL context never initialized throws inside pickObject;
    // the guard must short-circuit before touching it.
    expect(safePickIndex({ pickObject }, false, opts)).toBe(-1);
    expect(pickObject).not.toHaveBeenCalled();
  });

  it("returns the picked index when the deck is present and WebGL is available", () => {
    const pickObject = vi.fn(() => ({ index: 7 }));
    expect(safePickIndex({ pickObject }, true, opts)).toBe(7);
    expect(pickObject).toHaveBeenCalledWith(opts);
  });

  it("returns -1 when nothing is under the cursor", () => {
    expect(safePickIndex({ pickObject: () => undefined }, true, opts)).toBe(-1);
    expect(safePickIndex({ pickObject: () => null }, true, opts)).toBe(-1);
  });
});
