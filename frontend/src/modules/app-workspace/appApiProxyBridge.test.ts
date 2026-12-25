import { beforeEach, describe, expect, it, vi } from "vitest";

import { apiFetch, apiFetchArrayBuffer } from "@/api/client";

import {
  AppApiFailureError,
  AppApiJsonBuffer,
  dispatchAppApiRpc,
  isAppApiWriteRequest,
  isRawJsonApiRequest,
} from "./appApiProxyBridge";
import {
  createOntologyReads,
  CURRENT_PROJECT,
} from "../../../../sdks/typescript/src/ontology";
import { createOperations } from "../../../../sdks/typescript/src/operations";

vi.mock("@/api/client", () => ({
  apiFetch: vi.fn(),
  apiFetchArrayBuffer: vi.fn(),
}));

const fetchMock = vi.mocked(apiFetch);
const bufferFetchMock = vi.mocked(apiFetchArrayBuffer);
const signal = new AbortController().signal;
const ENTITY = "a0000147-0000-4000-8000-000000000147";

/** The workspace module's transport, exactly as appSdkModule wires it. */
const workspaceReads = createOntologyReads(
  {
    get: (path, query) =>
      dispatchAppApiRpc("project-1", { method: "GET", path, query }, signal),
    post: (path, query, body) =>
      dispatchAppApiRpc(
        "project-1",
        { method: "POST", path, query, body },
        signal,
      ),
  },
  CURRENT_PROJECT,
);

describe("app api proxy bridge", () => {
  beforeEach(() => {
    fetchMock.mockReset();
    bufferFetchMock.mockReset();
  });

  it("keeps compact summary JSON encoded through the host bridge", async () => {
    const buffer = new TextEncoder().encode('{"items":[]}').buffer;
    bufferFetchMock.mockResolvedValue(buffer);
    const args = {
      method: "POST",
      path: "/ontology/entities/timeseries-snapshot/batch",
      query: { project_id: CURRENT_PROJECT },
      body: {
        entity_ids: [],
        history_summary: { wire_format: "compact" },
      },
    };

    expect(isRawJsonApiRequest("api", args)).toBe(true);
    const result = await dispatchAppApiRpc("project-1", args, signal);

    expect(result).toBeInstanceOf(AppApiJsonBuffer);
    expect((result as AppApiJsonBuffer).buffer).toBe(buffer);
    expect(bufferFetchMock).toHaveBeenCalledWith(
      "/ontology/entities/timeseries-snapshot/batch?project_id=project-1",
      expect.objectContaining({
        method: "POST",
        headers: { "Content-Type": "application/json" },
      }),
    );
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("keeps columnar summary JSON encoded through the host bridge", () => {
    expect(
      isRawJsonApiRequest("api", {
        method: "POST",
        path: "/ontology/entities/timeseries-snapshot/batch",
        query: { project_id: CURRENT_PROJECT },
        body: { entity_ids: [], history_summary: { wire_format: "columnar" } },
      }),
    ).toBe(true);
    expect(
      isRawJsonApiRequest("api", {
        method: "POST",
        path: "/ontology/entities/timeseries-snapshot/batch",
        query: { project_id: CURRENT_PROJECT },
        body: { entity_ids: [], history_summary: { wire_format: "objects" } },
      }),
    ).toBe(false);
  });

  it("does not enable raw transfer from a query flag or another route", () => {
    expect(
      isRawJsonApiRequest("api", {
        method: "POST",
        path: "/ontology/entities/batch",
        query: { wire_format: "compact" },
        body: { history_summary: { wire_format: "compact" } },
      }),
    ).toBe(false);
    expect(
      isRawJsonApiRequest("api", {
        method: "POST",
        path: "/ontology/entities/timeseries-snapshot/batch",
        query: { wire_format: "compact" },
        body: {},
      }),
    ).toBe(false);
  });

  it("keeps projected snapshot pages encoded through the host bridge", async () => {
    const buffer = new TextEncoder().encode('{"items":[]}').buffer;
    bufferFetchMock.mockResolvedValue(buffer);
    const result = await dispatchAppApiRpc(
      "project-1",
      {
        method: "GET",
        path: "/ontology/entities/page",
        query: {
          entity_type: "basketball_team",
          fields: ["teammarket", "divisionid"],
          snapshot_as_of: "2026-09-15T00:00:00Z",
          limit: 10_000,
        },
      },
      signal,
    );

    expect(result).toBeInstanceOf(AppApiJsonBuffer);
    expect(bufferFetchMock).toHaveBeenCalledOnce();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("serves an ordered, projected page and the caller never supplies the project", async () => {
    fetchMock.mockResolvedValue({
      items: [{ id: ENTITY, properties: { rating: 0.9 } }],
      limit: 500,
      requested_limit: 500,
      effective_limit: 500,
      has_more: true,
      next_cursor: "abc",
      total: 412,
    });

    const page = await workspaceReads.listEntities({
      entityType: "player_season",
      orderBy: "rating:desc",
      fields: ["rating"],
      limit: 500,
      includeTotal: true,
    });

    const url = fetchMock.mock.calls[0]?.[0] ?? "";
    expect(url.startsWith("/ontology/entities/page?")).toBe(true);
    expect(url).toContain("project_id=project-1");
    expect(url).not.toContain(`project_id=${CURRENT_PROJECT}`);
    expect(url).toContain("order_by=rating%3Adesc");
    expect(url).toContain("fields=rating");
    expect(url).toContain("limit=500");
    expect(page).toEqual({
      items: [{ id: ENTITY, properties: { rating: 0.9 } }],
      limit: 500,
      requestedLimit: 500,
      effectiveLimit: 500,
      offset: 0,
      hasMore: true,
      nextCursor: "abc",
      nextOffset: 1,
      total: 412,
    });
  });

  it("substitutes the workspace project into the entity types path", async () => {
    fetchMock.mockResolvedValue({ entity_types: [{ name: "player" }] });
    const types = await workspaceReads.listEntityTypes();
    expect(fetchMock.mock.calls[0]?.[0]).toBe(
      "/projects/project-1/ontology/effective?project_id=project-1",
    );
    expect(types).toEqual([{ name: "player" }]);
  });

  it("posts batch reads with bounded bodies", async () => {
    fetchMock.mockResolvedValue({
      valid_at: null,
      valid_from: "2024-01-01T00:00:00Z",
      valid_to: "2024-12-31T00:00:00Z",
      items: [
        {
          entity_id: ENTITY,
          relationships: [{ id: "r1" }],
          relationships_window: { total: 3, has_more: true },
        },
      ],
    });
    const batch = await workspaceReads.getEntitiesRelationships([ENTITY], {
      relationshipType: "played_for",
      validFrom: "2024-01-01T00:00:00Z",
      validTo: "2024-12-31T00:00:00Z",
      limitPerEntity: 1,
      view: "summary",
    });
    const [url, init] = fetchMock.mock.calls[0] ?? [];
    expect(url).toBe(
      "/ontology/entities/relationships/batch?project_id=project-1",
    );
    expect(init?.method).toBe("POST");
    expect(JSON.parse(String(init?.body))).toEqual({
      entity_ids: [ENTITY],
      relationship_type: "played_for",
      valid_at: null,
      valid_from: "2024-01-01T00:00:00Z",
      valid_to: "2024-12-31T00:00:00Z",
      limit_per_entity: 1,
      view: "summary",
    });
    expect(batch.validFrom).toBe("2024-01-01T00:00:00Z");
    expect(batch.validTo).toBe("2024-12-31T00:00:00Z");
    expect(batch.items[0]).toEqual({
      entityId: ENTITY,
      items: [{ id: "r1" }],
      total: 3,
      hasMore: true,
    });
  });

  it("walks relationships in one read-only call through the workspace project", async () => {
    fetchMock.mockResolvedValue({
      start_entity_ids: [ENTITY],
      edges: [{ id: "r1", depth: 1 }],
      entities: [
        {
          id: ENTITY,
          entity_type: "coach",
          canonical_name: "Ada",
          depth: 0,
        },
      ],
      depth_reached: 1,
      truncated: false,
      truncated_reason: null,
    });
    const walk = await workspaceReads.traverseRelationships([ENTITY], {
      relationshipTypes: ["mentored"],
      direction: "both",
      maxDepth: 4,
    });
    const [url, init] = fetchMock.mock.calls[0] ?? [];
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(url).toBe("/ontology/relationships/traverse?project_id=project-1");
    expect(init?.method).toBe("POST");
    expect(JSON.parse(String(init?.body))).toEqual({
      start_entity_ids: [ENTITY],
      relationship_types: ["mentored"],
      direction: "both",
      max_depth: 4,
    });
    expect(walk.edges).toEqual([{ id: "r1", depth: 1 }]);
    expect(walk.entities).toEqual([
      { id: ENTITY, entityType: "coach", canonicalName: "Ada", depth: 0 },
    ]);
    expect(walk.truncated).toBe(false);
    expect(
      isAppApiWriteRequest({
        method: "POST",
        path: "/ontology/relationships/traverse",
      }),
    ).toBe(false);
  });

  it("refuses a relationship traversal to a path the bridge does not allow", async () => {
    await expect(
      dispatchAppApiRpc(
        "project-1",
        { method: "POST", path: "/ontology/relationships/traverse/extra" },
        signal,
      ),
    ).rejects.toThrow();
  });

  it("resolves source identifiers through the workspace project", async () => {
    fetchMock.mockResolvedValue({
      namespace: "court_metrics_team_id",
      entity_type: null,
      items: [
        {
          value: "103361",
          normalized_value: "103361",
          status: "resolved",
          reason: null,
          matches: [
            {
              entity_id: ENTITY,
              entity_type: "team",
              canonical_name: "Bob Jones University men basketball",
              matched_via: "merged_member",
              merged_member_ids: ["5f1c8d81-0000-4000-8000-000000000000"],
            },
          ],
        },
      ],
    });
    const result = await workspaceReads.resolveIdentifiers(
      "court_metrics_team_id",
      [103361],
    );
    const [url, init] = fetchMock.mock.calls[0] ?? [];
    expect(url).toBe("/ontology/identifiers/resolve?project_id=project-1");
    expect(init?.method).toBe("POST");
    expect(JSON.parse(String(init?.body))).toEqual({
      namespace: "court_metrics_team_id",
      values: ["103361"],
      entity_type: null,
    });
    expect(result.items[0]?.matches[0]).toEqual({
      entityId: ENTITY,
      entityType: "team",
      canonicalName: "Bob Jones University men basketball",
      matchedVia: "merged_member",
      mergedMemberIds: ["5f1c8d81-0000-4000-8000-000000000000"],
    });
  });

  it("preserves structured write failures and rethrows unknown transport failures", async () => {
    const structured = {
      status: 409,
      message: "conflict",
      rawDetail: { code: "operation_run_already_open" },
    };
    fetchMock.mockRejectedValueOnce(structured);
    try {
      await dispatchAppApiRpc(
        "project-1",
        {
          method: "POST",
          path: "/ontology/operation-runs",
          body: {},
        },
        signal,
      );
      throw new Error("expected write to fail");
    } catch (error) {
      expect(error).toBeInstanceOf(AppApiFailureError);
      expect(error).toMatchObject({
        name: "AppApiFailureError",
        status: 409,
        code: "operation_run_already_open",
        message: "conflict",
        reportAsPreviewError: false,
      });
    }

    for (const unknownFailure of [null, "offline", { message: "incomplete" }]) {
      fetchMock.mockRejectedValueOnce(unknownFailure);
      try {
        await dispatchAppApiRpc(
          "project-1",
          {
            method: "POST",
            path: "/ontology/operation-runs",
            body: {},
          },
          signal,
        );
        throw new Error("expected write to fail");
      } catch (error) {
        expect(error).toBe(unknownFailure);
      }
    }
  });

  it("refuses routes outside the read allowlist and any project override", async () => {
    await expect(
      dispatchAppApiRpc(
        "project-1",
        {
          method: "POST",
          path: "/ontology/relationships",
          query: {},
          body: {},
        },
        signal,
      ),
    ).rejects.toThrow("not available to apps");
    await expect(
      dispatchAppApiRpc(
        "project-1",
        { method: "GET", path: "/ontology/entities/page?x=1", query: {} },
        signal,
      ),
    ).rejects.toThrow("api path is not valid");
    await expect(
      dispatchAppApiRpc(
        "project-1",
        { method: "DELETE", path: "/ontology/entities/page", query: {} },
        signal,
      ),
    ).rejects.toThrow("not available to apps");
    fetchMock.mockResolvedValue({ items: [] });
    await dispatchAppApiRpc(
      "project-1",
      {
        method: "GET",
        path: "/ontology/entities/page",
        query: { project_id: "someone-else", limit: 1 },
      },
      signal,
    );
    expect(fetchMock.mock.calls[0]?.[0]).toBe(
      "/ontology/entities/page?limit=1&project_id=project-1",
    );
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("lets an app read an entity's computed values in the workspace project", async () => {
    fetchMock.mockResolvedValue({
      entity_id: ENTITY,
      values: [],
      stale_count: 0,
    });
    await dispatchAppApiRpc(
      "project-1",
      {
        method: "GET",
        path: `/ontology/entities/${ENTITY}/computed-values`,
        query: { property_name: "cut_m3" },
      },
      signal,
    );
    expect(fetchMock.mock.calls.map((call) => call[0])).toEqual([
      `/ontology/entities/${ENTITY}/computed-values?property_name=cut_m3&project_id=project-1`,
    ]);
    await expect(
      dispatchAppApiRpc(
        "project-1",
        {
          method: "POST",
          path: `/ontology/entities/${ENTITY}/computed-values`,
          query: {},
          body: {},
        },
        signal,
      ),
    ).rejects.toThrow("not available to apps");
  });

  it("lets an app read one entity's brief and the recorded scores list", async () => {
    fetchMock.mockResolvedValue({ rows: [] });
    await dispatchAppApiRpc(
      "project-1",
      {
        method: "GET",
        path: "/network/entity/11111111-1111-4111-8111-111111111111/brief",
        query: { project_id: "project-1", score_property: "cii_score" },
      },
      signal,
    );
    await dispatchAppApiRpc(
      "project-1",
      { method: "GET", path: "/network/entity-scores", query: { limit: 40 } },
      signal,
    );
    expect(fetchMock.mock.calls.map((call) => call[0])).toEqual([
      "/network/entity/11111111-1111-4111-8111-111111111111/brief?score_property=cii_score&project_id=project-1",
      "/network/entity-scores?limit=40&project_id=project-1",
    ]);
    await expect(
      dispatchAppApiRpc(
        "project-1",
        { method: "POST", path: "/network/entity-scores", query: {}, body: {} },
        signal,
      ),
    ).rejects.toThrow("not available to apps");
  });

  it("validates options before any request leaves the sandbox", async () => {
    await expect(workspaceReads.listEntities({ limit: 0 })).rejects.toThrow(
      "limit must be an integer of at least 1",
    );
    await expect(
      workspaceReads.listEntities({ cursor: "abc", offset: 5 }),
    ).rejects.toThrow("cannot be combined");
    await expect(workspaceReads.getEntities(["nope"])).rejects.toThrow(
      "must be a UUID",
    );
    await expect(
      workspaceReads.listEntities({ bogus: true } as unknown as Parameters<
        typeof workspaceReads.listEntities
      >[0]),
    ).rejects.toThrow("Unknown listEntities option: bogus");
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("keeps the single-entity relationship and snapshot shapes", async () => {
    fetchMock.mockResolvedValueOnce({
      valid_at: null,
      valid_from: "2024-01-01T00:00:00Z",
      valid_to: "2024-12-31T00:00:00Z",
      relationships: [{ id: "relationship-1" }],
      relationships_window: { has_more: true, total: 12 },
    });
    const window = await workspaceReads.listEntityRelationships(ENTITY, {
      relationshipType: "coaches_team",
      validFrom: "2024-01-01T00:00:00Z",
      validTo: "2024-12-31T00:00:00Z",
      limit: 1,
      offset: 4,
    });
    expect(fetchMock.mock.calls[0]?.[0]).toContain(
      `/ontology/entities/${ENTITY}/relationships?`,
    );
    expect(fetchMock.mock.calls[0]?.[0]).toContain(
      "valid_from=2024-01-01T00%3A00%3A00Z",
    );
    expect(window).toEqual({
      items: [{ id: "relationship-1" }],
      total: 12,
      limit: 1,
      offset: 4,
      hasMore: true,
      nextOffset: 5,
      validAt: null,
      validFrom: "2024-01-01T00:00:00Z",
      validTo: "2024-12-31T00:00:00Z",
    });

    fetchMock.mockResolvedValueOnce({
      entity_id: ENTITY,
      values: [{ property_name: "continuity", value: 0.82 }],
    });
    const snapshot = await workspaceReads.getEntityTimeSeriesSnapshot(ENTITY, {
      asOf: "2024-07-01T00:00:00Z",
    });
    expect(fetchMock.mock.calls[1]?.[0]).toContain(
      `/network/entity/${ENTITY}/timeseries-snapshot?`,
    );
    expect(snapshot).toMatchObject({
      values: [{ property_name: "continuity", value: 0.82 }],
    });
  });

  it("forwards a document-evidence property write in the app's project", async () => {
    const DOCUMENT = "a0000112-0000-4000-9000-000000000112";
    const OTHER_PROJECT = "a0000139-0000-4000-8000-000000000139";
    const send = (body: unknown) =>
      dispatchAppApiRpc(
        "project-1",
        {
          method: "POST",
          path: `/ontology/entities/${ENTITY}/properties/max%20flow/document-evidence`,
          query: {},
          body,
        },
        signal,
      );
    const workspaceWrites = createOperations(
      {
        get: (path, query) =>
          dispatchAppApiRpc(
            "project-1",
            { method: "GET", path, query },
            signal,
          ),
        post: (path, query, body) =>
          dispatchAppApiRpc(
            "project-1",
            { method: "POST", path, query, body },
            signal,
          ),
        patch: (path, query, body) =>
          dispatchAppApiRpc(
            "project-1",
            { method: "PATCH", path, query, body },
            signal,
          ),
      },
      CURRENT_PROJECT,
    );
    fetchMock.mockResolvedValueOnce({ entity_id: ENTITY });

    await workspaceWrites.assertPropertyFromDocument(ENTITY, "max flow", {
      value: 120,
      documentId: DOCUMENT,
      pageNumber: 14,
      quote: "shall not exceed 120 gallons per minute",
    });

    const [url, init] = fetchMock.mock.calls[0] ?? [];
    expect(url).toBe(
      `/ontology/entities/${ENTITY}/properties/max%20flow/document-evidence?project_id=project-1`,
    );
    expect(init?.method).toBe("POST");
    expect(JSON.parse(String(init?.body))).toEqual({
      value: 120,
      document_id: DOCUMENT,
      page_number: 14,
      quote: "shall not exceed 120 gallons per minute",
      corrects: false,
    });
    expect(
      isAppApiWriteRequest({
        method: "POST",
        path: `/ontology/entities/${ENTITY}/properties/limit/document-evidence`,
      }),
    ).toBe(true);
    // A write naming another project is refused by the host, not forwarded.
    await expect(send({ project_id: OTHER_PROJECT })).rejects.toThrow();
    await expect(
      dispatchAppApiRpc(
        "project-1",
        {
          method: "POST",
          path: `/ontology/entities/${ENTITY}/properties/a/b/document-evidence`,
          body: {},
        },
        signal,
      ),
    ).rejects.toThrow();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});
