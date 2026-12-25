import { beforeEach, describe, expect, it, vi } from "vitest";

import { claimSetupAutoOpen, doneCount, researchPathFor } from "./setupModel";

function stubStorage(throwing = false) {
  const store = new Map<string, string>();
  vi.stubGlobal("window", {
    sessionStorage: {
      getItem: (key: string) => {
        if (throwing) throw new Error("blocked");
        return store.get(key) ?? null;
      },
      setItem: (key: string, value: string) => {
        if (throwing) throw new Error("blocked");
        store.set(key, value);
      },
    },
  });
}

describe("claimSetupAutoOpen", () => {
  beforeEach(() => stubStorage());

  it("allows the redirect once per project per session", () => {
    expect(claimSetupAutoOpen("p1")).toBe(true);
    expect(claimSetupAutoOpen("p1")).toBe(false);
    expect(claimSetupAutoOpen("p2")).toBe(true);
  });

  it("still redirects when storage is blocked", () => {
    stubStorage(true);
    expect(claimSetupAutoOpen("p1")).toBe(true);
  });
});

describe("doneCount", () => {
  it("counts done steps", () => {
    expect(
      doneCount([{ status: "done" }, { status: "todo" }, { status: "done" }]),
    ).toBe(2);
  });
});

describe("researchPathFor", () => {
  it("passes the goal as the first message of a new chat", () => {
    expect(researchPathFor("p1", "Track orders & shipments")).toBe(
      "/projects/p1/research?new=1&q=Track%20orders%20%26%20shipments",
    );
  });
  it("omits q without a goal", () => {
    expect(researchPathFor("p1", null)).toBe("/projects/p1/research");
    expect(researchPathFor("p1", "   ")).toBe("/projects/p1/research");
  });
});
