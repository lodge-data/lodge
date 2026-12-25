import { describe, expect, it } from "vitest";

import { clickthroughFor } from "../src/modules/notifications/routing";
import type { NotificationItem } from "../src/modules/notifications/api";

function row(
  verb: string,
  payload: Record<string, unknown> = {},
  scope: Partial<
    Pick<NotificationItem, "project_id" | "asset_kind" | "asset_id">
  > = {},
): NotificationItem {
  return {
    id: "00000000-0000-0000-0000-000000000000",
    event_id: "00000000-0000-0000-0000-000000000001",
    delivery: "in_app",
    project_id: scope.project_id ?? null,
    asset_kind: scope.asset_kind ?? null,
    asset_id: scope.asset_id ?? null,
    read_at: null,
    delivered_at: new Date().toISOString(),
    verb,
    payload,
  };
}

describe("clickthroughFor", () => {
  it("returns null for unknown verbs without asset scope", () => {
    expect(clickthroughFor(row("project.created"))).toBeNull();
  });

  it("routes saved_search.alert to /search?saved_search=<id>", () => {
    const id = "11111111-2222-3333-4444-555555555555";
    expect(
      clickthroughFor(row("saved_search.alert", { saved_search_id: id })),
    ).toBe(`/search?saved_search=${id}`);
  });

  it("routes agent.input_requested to the setup page card", () => {
    const project = "99999999-2222-3333-4444-555555555555";
    expect(
      clickthroughFor(
        row("agent.input_requested", { request_id: "req 1" }, { project_id: project }),
      ),
    ).toBe(`/projects/${project}/setup?request=req%201`);
  });

  it("routes agent.input_requested without a request id to the setup page", () => {
    const project = "99999999-2222-3333-4444-555555555555";
    expect(
      clickthroughFor(row("agent.input_requested", {}, { project_id: project })),
    ).toBe(`/projects/${project}/setup`);
  });

  it("has no destination for agent.input_requested without a project", () => {
    expect(clickthroughFor(row("agent.input_requested", { request_id: "r" }))).toBeNull();
  });

  it("returns null when saved_search_id is missing", () => {
    // Defensive: if payload arrives without the id (e.g. an older
    // event before the allowlist included it) the row marks-read
    // on click but doesn't navigate — better than a broken /search
    // URL.
    expect(clickthroughFor(row("saved_search.alert", {}))).toBeNull();
  });

  it("returns null when saved_search_id is not a string", () => {
    expect(
      clickthroughFor(row("saved_search.alert", { saved_search_id: 42 })),
    ).toBeNull();
  });

  it("URL-encodes the saved_search_id", () => {
    // UUIDs don't actually contain special chars but the
    // encodeURIComponent guard is what protects against future
    // payload-id formats; pin the contract.
    const id = "abc def";
    expect(
      clickthroughFor(row("saved_search.alert", { saved_search_id: id })),
    ).toBe("/search?saved_search=abc%20def");
  });

  describe("ontology.operation.approval_requested", () => {
    const PROJECT = "00000000-1111-2222-3333-444444444444";
    const ASSET = "55555555-6666-7777-8888-999999999999";

    it("routes to the project approvals surface, not the target entity", () => {
      // The event carries the target entity as its asset, but the
      // recipient's job is to decide on the pending run — the verb
      // branch must win over the asset-detail fallback.
      expect(
        clickthroughFor(
          row(
            "ontology.operation.approval_requested",
            { operation_run_id: "run-1", operation: "send_message" },
            { project_id: PROJECT, asset_kind: "entity", asset_id: ASSET },
          ),
        ),
      ).toBe(`/projects/${PROJECT}/approvals`);
    });

    it("returns null without a project id", () => {
      expect(
        clickthroughFor(
          row(
            "ontology.operation.approval_requested",
            { operation_run_id: "run-1" },
            { asset_kind: "entity", asset_id: ASSET },
          ),
        ),
      ).toBeNull();
    });
  });

  describe("asset-detail fallback", () => {
    const PROJECT = "00000000-1111-2222-3333-444444444444";
    const ASSET = "55555555-6666-7777-8888-999999999999";

    it("routes asset.tag.added on a document to the document detail page", () => {
      expect(
        clickthroughFor(
          row(
            "asset.tag.added",
            { label: "pii" },
            { project_id: PROJECT, asset_kind: "document", asset_id: ASSET },
          ),
        ),
      ).toBe(`/projects/${PROJECT}/documents/${ASSET}/open`);
    });

    it("routes asset.archive on a datatable to the table detail page", () => {
      expect(
        clickthroughFor(
          row(
            "asset.archive",
            {},
            { project_id: PROJECT, asset_kind: "datatable", asset_id: ASSET },
          ),
        ),
      ).toBe(`/projects/${PROJECT}/tables/${ASSET}/open`);
    });

    it("routes note.upsert on an entity to the entity detail page", () => {
      expect(
        clickthroughFor(
          row(
            "note.upsert",
            {},
            { project_id: PROJECT, asset_kind: "entity", asset_id: ASSET },
          ),
        ),
      ).toBe(`/projects/${PROJECT}/entities/${ASSET}`);
    });

    it("routes network_mapping assets to the live network graph view", () => {
      expect(
        clickthroughFor(
          row(
            "asset.materialized",
            {},
            {
              project_id: PROJECT,
              asset_kind: "network_mapping",
              asset_id: ASSET,
            },
          ),
        ),
      ).toBe(`/projects/${PROJECT}/network?source=mapping&id=${ASSET}`);
    });

    it("returns null when project_id is missing (project.deleted shape)", () => {
      // project.deleted intentionally NULLs project_id — the project
      // is gone and we can't navigate there. The row marks-read on
      // click but doesn't try to construct a /projects/null/... URL.
      expect(
        clickthroughFor(
          row(
            "asset.tag.added",
            {},
            { project_id: null, asset_kind: "document", asset_id: ASSET },
          ),
        ),
      ).toBeNull();
    });

    it("routes unknown asset_kind to the generic asset page", () => {
      // A future backend kind the frontend doesn't render yet still
      // has a stable project-scoped asset detail route.
      expect(
        clickthroughFor(
          row(
            "asset.tag.added",
            {},
            {
              project_id: PROJECT,
              asset_kind: "future_unknown_kind" as unknown as never,
              asset_id: ASSET,
            },
          ),
        ),
      ).toBe(`/projects/${PROJECT}/assets/${ASSET}`);
    });

    it("does not fall through for saved_search.alert without an id", () => {
      // The saved_search.alert payload's asset_kind/asset_id reference
      // the FIRST new hit, not the saved search itself. Routing the
      // user there silently when saved_search_id is absent would lie
      // about what the click does — saved_search.alert returns null
      // explicitly rather than falling through to the asset path.
      expect(
        clickthroughFor(
          row(
            "saved_search.alert",
            {},
            {
              project_id: PROJECT,
              asset_kind: "document",
              asset_id: ASSET,
            },
          ),
        ),
      ).toBeNull();
    });
  });
});
