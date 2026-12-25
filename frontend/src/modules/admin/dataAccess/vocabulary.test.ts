import { beforeEach, describe, expect, it, vi } from "vitest";

const { apiFetch } = vi.hoisted(() => ({ apiFetch: vi.fn() }));
vi.mock("@/api/client", () => ({ apiFetch }));

import {
  chooseProblem,
  listTenantDimensions,
  mergeCandidates,
  nameProblem,
  resultLines,
  reviewLines,
  sharedBadge,
  unifyDimensions,
  type TenantDimension,
} from "./vocabulary";

const dimension = (over: Partial<TenantDimension>): TenantDimension => ({
  id: "a",
  kind: "scope",
  name: "Department",
  key: "department",
  tenant_wide: false,
  case_sensitive: false,
  administering_project_id: "p1",
  key_count: 3,
  sealed_key_count: 0,
  projects: [{ project_id: "p1", project_name: "Plant", key: "department" }],
  ...over,
});

describe("vocabulary api client", () => {
  beforeEach(() => apiFetch.mockReset());

  it("lists tenant dimensions with the tenant header", async () => {
    apiFetch.mockResolvedValue({ dimensions: [] });
    await listTenantDimensions("tenant-1");
    const [path, init] = apiFetch.mock.calls[0];
    expect(path).toBe("/admin/access/vocabulary/dimensions");
    expect(new Headers(init.headers).get("X-Tenant-Id")).toBe("tenant-1");
  });

  it("posts the unify body as given", async () => {
    apiFetch.mockResolvedValue({ id: "u" });
    const body = {
      survivor_id: "s",
      merged_ids: ["m"],
      key: "dept",
      name: "Department",
    };
    await unifyDimensions("tenant-1", body);
    const [path, init] = apiFetch.mock.calls[0];
    expect(path).toBe("/admin/access/vocabulary/unify");
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body)).toEqual(body);
  });
});

describe("combine validation", () => {
  it("requires a survivor and at least one dimension to merge", () => {
    expect(chooseProblem(undefined, [])).toBe("Choose the dimension to keep.");
    expect(chooseProblem(dimension({}), [])).toBe(
      "Choose at least one dimension to combine into it.",
    );
    expect(chooseProblem(dimension({}), [dimension({ id: "b" })])).toBeNull();
  });

  it("limits merged dimensions to fifty", () => {
    const many = Array.from({ length: 51 }, (_, i) =>
      dimension({ id: `m${i}` }),
    );
    expect(chooseProblem(dimension({}), many)).toContain("at most 50");
  });

  it("checks the name and key lengths", () => {
    expect(nameProblem("", "k")).toContain("name");
    expect(nameProblem("Name", " ")).toContain("key");
    expect(nameProblem("Name", "k".repeat(65))).toContain("64");
    expect(nameProblem("n".repeat(201), "k")).toContain("200");
    expect(nameProblem("Name", "key")).toBeNull();
  });

  it("offers only dimensions of the same kind and case rule", () => {
    const survivor = dimension({ id: "s" });
    const all = [
      survivor,
      dimension({ id: "same" }),
      dimension({ id: "marking", kind: "marking" }),
      dimension({ id: "cased", case_sensitive: true }),
    ];
    expect(mergeCandidates(all, survivor).map((d) => d.id)).toEqual(["same"]);
    expect(mergeCandidates(all, undefined)).toEqual([]);
  });
});

describe("review and result text", () => {
  it("states what changes and that it cannot be undone", () => {
    const text = reviewLines(
      dimension({ id: "s" }),
      [
        dimension({
          id: "m",
          name: "Dept",
          projects: [{ project_id: "p2", project_name: "Office", key: "dept" }],
        }),
      ],
      " Department ",
      " dept ",
    ).join("\n");
    expect(text).toContain("organization-wide key dept");
    expect(text).toContain("Office, Plant");
    expect(text).toContain("cannot be undone");
    expect(text).toContain("audit log");
    expect(text).not.toContain("Sealed markings stay sealed");
  });

  it("names each project and does not claim a rename when the name stays", () => {
    const lines = reviewLines(
      dimension({ id: "s" }),
      [
        dimension({
          id: "m",
          projects: [
            { project_id: "p2", project_name: "Office", key: "department" },
          ],
        }),
      ],
      "Department",
      "department",
    );
    expect(lines[0]).toBe(
      "Department in Plant is kept, with the organization-wide key department.",
    );
    expect(lines[0]).not.toContain("renamed");
    expect(lines[1]).toBe(
      "This dimension is removed and its keys move into the kept one: Department in Office.",
    );
  });

  it("says renamed only when the name changes and pluralizes the removals", () => {
    const lines = reviewLines(
      dimension({ id: "s" }),
      [
        dimension({
          id: "a",
          projects: [{ project_id: "p2", project_name: "Office", key: "d" }],
        }),
        dimension({
          id: "b",
          projects: [{ project_id: "p3", project_name: "Yard", key: "d" }],
        }),
      ],
      "Division",
      "division",
    );
    expect(lines[0]).toContain("is kept and renamed Division");
    expect(lines[1]).toContain("These dimensions are removed");
    expect(lines[1]).toContain("Department in Office, Department in Yard");
  });

  it("explains that sealed markings stay sealed", () => {
    const text = reviewLines(
      dimension({ id: "s", kind: "marking", sealed_key_count: 2 }),
      [dimension({ id: "m", kind: "marking" })],
      "PII",
      "pii",
    ).join("\n");
    expect(text).toContain("Sealed markings stay sealed");
    expect(text).toContain("two people");
  });

  it("reports only the counts that are not zero", () => {
    const lines = resultLines({
      keys_moved: 1,
      keys_merged: 0,
      tuples_rewritten: 12,
      grants_collapsed: 0,
      grants_rewritten: 0,
      rules_rewritten: 2,
      visibility_rows: 0,
    });
    expect(lines).toEqual([
      "1 key moved into the combined dimension.",
      "12 record labels updated.",
      "2 rules updated.",
    ]);
  });

  it("says nothing else changed when every count is zero", () => {
    expect(
      resultLines({
        keys_moved: 0,
        keys_merged: 0,
        tuples_rewritten: 0,
        grants_collapsed: 0,
        grants_rewritten: 0,
        rules_rewritten: 0,
        visibility_rows: 0,
      }),
    ).toEqual(["Nothing else needed to change."]);
  });
});

describe("shared badge", () => {
  it("shows the project count, the organization, or nothing", () => {
    expect(sharedBadge({ tenant_wide: false, project_count: 3 })).toBe(
      "3 projects",
    );
    expect(sharedBadge({ tenant_wide: true, project_count: 1 })).toBe(
      "Whole organization",
    );
    expect(sharedBadge({ tenant_wide: false, project_count: 1 })).toBeNull();
  });
});
