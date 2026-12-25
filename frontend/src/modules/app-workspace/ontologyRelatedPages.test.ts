import { describe, expect, it, vi } from "vitest";
import {
  createOntologyReads,
  CURRENT_PROJECT,
} from "../../../../sdks/typescript/src/ontology";
import { dispatchAppApiRpc } from "./appApiProxyBridge";
import { apiFetch } from "@/api/client";

vi.mock("@/api/client", () => ({ apiFetch: vi.fn() }));

describe("relationship-filtered entity pages", () => {
  it("carries a complete large cohort through the shared SDK and bridge", async () => {
    vi.mocked(apiFetch).mockResolvedValue({
      items: [],
      has_more: false,
      total: 0,
    });
    const signal = new AbortController().signal;
    const reads = createOntologyReads(
      {
        get: vi.fn(),
        post: (path, query, body) =>
          dispatchAppApiRpc(
            "project-1",
            { method: "POST", path, query, body },
            signal,
          ),
      },
      CURRENT_PROJECT,
    );
    const ids = Array.from(
      { length: 2300 },
      (_, index) =>
        `00000000-0000-4000-8000-${index.toString(16).padStart(12, "0")}`,
    );
    await reads.listEntities({
      relationshipType: "coaches",
      relatedEntityIds: ids,
      search: "Coach",
      validFrom: "2025-08-01T00:00:00Z",
      validTo: "2026-07-31T23:59:59Z",
      limit: 50,
    });
    const [url, init] = vi.mocked(apiFetch).mock.calls.at(-1)!;
    expect(String(url).length).toBeLessThan(8000);
    expect(
      new URL(String(url), "https://lodge.test").searchParams.get("project_id"),
    ).toBe("project-1");
    expect(init?.method).toBe("POST");
    const query = new URL(String(url), "https://lodge.test").searchParams;
    expect(query.get("valid_from")).toBe("2025-08-01T00:00:00Z");
    expect(query.get("valid_to")).toBe("2026-07-31T23:59:59Z");
    expect(JSON.parse(String(init?.body))).toEqual({ entity_ids: ids });
  });
  it("sends explicit cohorts in a read-only scoped POST, including empty cohorts", async () => {
    vi.mocked(apiFetch).mockResolvedValue({
      items: [],
      total: 0,
      has_more: false,
    });
    const signal = new AbortController().signal;
    const reads = createOntologyReads(
      {
        get: vi.fn(),
        post: (path, query, body) =>
          dispatchAppApiRpc(
            "project-1",
            {
              method: "POST",
              path,
              query,
              body,
            },
            signal,
          ),
      },
      CURRENT_PROJECT,
    );
    for (const ids of [["00000000-0000-4000-8000-000000000001"], []]) {
      await reads.listEntities({
        relationshipType: "coaches",
        relatedEntityIds: ids,
      });
      const [url, init] = vi.mocked(apiFetch).mock.calls.at(-1)!;
      expect(
        new URL(String(url), "https://lodge.test").searchParams.get(
          "project_id",
        ),
      ).toBe("project-1");
      expect(init?.method).toBe("POST");
      expect(JSON.parse(String(init?.body))).toEqual({ entity_ids: ids });
    }
  });
  it("passes the same filters through the scoped workspace bridge", async () => {
    vi.mocked(apiFetch).mockResolvedValue({
      items: [{ id: "coach" }],
      total: 1,
      has_more: false,
    });
    const reads = createOntologyReads(
      {
        get: (path, query) =>
          dispatchAppApiRpc(
            "project-1",
            { method: "GET", path, query },
            new AbortController().signal,
          ),
        post: vi.fn(),
      },
      CURRENT_PROJECT,
    );
    const result = await reads.listEntities({
      search: "A & B",
      relationshipType: "coaches",
      relationshipDirection: "outgoing",
      relatedEntityType: "team",
      validAt: "2026-01-01T00:00:00Z",
      relatedProp: ["gender:eq:FEMALE"],
      prop: ["active:eq:true"],
      limit: 50,
      includeTotal: true,
    });
    const query = new URL(
      String(vi.mocked(apiFetch).mock.calls.at(-1)?.[0]),
      "https://lodge.test",
    ).searchParams;
    expect(query.get("project_id")).toBe("project-1");
    expect(query.get("search")).toBe("A & B");
    expect(query.get("relationship_type")).toBe("coaches");
    expect(query.get("valid_at")).toBe("2026-01-01T00:00:00Z");
    expect(query.get("relationship_direction")).toBe("outgoing");
    expect(query.get("related_entity_type")).toBe("team");
    expect(query.getAll("related_prop")).toEqual(["gender:eq:FEMALE"]);
    expect(query.getAll("prop")).toEqual(["active:eq:true"]);
    expect(result.items).toEqual([{ id: "coach" }]);
    expect(result.total).toBe(1);
    expect(result.hasMore).toBe(false);
  });

  it("rejects invalid directions before a network request", async () => {
    const get = vi.fn();
    const reads = createOntologyReads({ get, post: vi.fn() }, "project");
    await expect(
      reads.listEntities({
        relationshipDirection: "sideways" as "outgoing",
      }),
    ).rejects.toThrow("relationshipDirection must be outgoing or incoming");
    expect(get).not.toHaveBeenCalled();
  });
});
