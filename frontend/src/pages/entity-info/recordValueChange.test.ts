import { beforeEach, describe, expect, it, vi } from "vitest";

import { apiFetch } from "@/api/client";

import { recordValueChange, replacesValue } from "./recordValueChange";

vi.mock("@/api/client", () => ({ apiFetch: vi.fn() }));

beforeEach(() => {
  vi.mocked(apiFetch).mockReset();
  vi.mocked(apiFetch).mockResolvedValue({} as never);
});

describe("recordValueChange", () => {
  it("records the change in one server operation", async () => {
    await recordValueChange({
      projectId: "project-1",
      entityId: "entity-1",
      property: "employer",
      newValue: "Globex",
      changedOn: "2026-03-01",
      previousSince: "2021-06-01",
    });
    expect(vi.mocked(apiFetch)).toHaveBeenCalledTimes(1);
    const [path, init] = vi.mocked(apiFetch).mock.calls[0];
    expect(path).toBe("/ontology/entities/entity-1/properties/employer/changes");
    expect(init?.method).toBe("POST");
    expect(JSON.parse(init?.body as string)).toMatchObject({
      project_id: "project-1",
      value: "Globex",
      changed_on: "2026-03-01T00:00:00Z",
      previous_since: "2021-06-01T00:00:00Z",
    });
  });

  it("sends no start for an old value whose start is unknown", async () => {
    await recordValueChange({
      projectId: "project-1",
      entityId: "entity-1",
      property: "employer",
      newValue: "Globex",
      changedOn: "2026-03-01",
      previousSince: null,
    });
    const [, init] = vi.mocked(apiFetch).mock.calls[0];
    expect(JSON.parse(init?.body as string).previous_since).toBeNull();
  });
});

describe("recordValueChange source write-back", () => {
  it("answers what happened to the source cells", async () => {
    const written = { property: "employer", status: "written", locations: ["CRM contact 42"] };
    vi.mocked(apiFetch).mockResolvedValue({ source_writeback: [written] } as never);
    const outcomes = await recordValueChange({
      projectId: "project-1",
      entityId: "entity-1",
      property: "employer",
      newValue: "Globex",
      changedOn: "2026-03-01",
      previousSince: null,
    });
    expect(outcomes).toEqual([written]);
  });

  it("answers no outcomes for a value not read from a source", async () => {
    const outcomes = await recordValueChange({
      projectId: "project-1",
      entityId: "entity-1",
      property: "employer",
      newValue: "Globex",
      changedOn: "2026-03-01",
      previousSince: null,
    });
    expect(outcomes).toEqual([]);
  });
});

describe("replacesValue", () => {
  it("treats filling a blank and retyping the same value as no replacement", () => {
    expect(replacesValue(null, "Acme")).toBe(false);
    expect(replacesValue("", "Acme")).toBe(false);
    expect(replacesValue([], ["Acme"])).toBe(false);
    expect(replacesValue("Head Coach", "  head   coach ")).toBe(false);
    expect(replacesValue(41, 41)).toBe(false);
  });

  it("sees a different value as a replacement", () => {
    expect(replacesValue("Acme", "Globex")).toBe(true);
    expect(replacesValue(41, 42)).toBe(true);
  });
});
