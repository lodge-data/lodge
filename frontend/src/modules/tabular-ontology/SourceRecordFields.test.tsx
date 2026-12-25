// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, describe, expect, it, vi } from "vitest";

import { apiFetch } from "@/api/client";
import type { RelationshipTargetContext } from "./foreignRelationshipTargets";
import {
  readsSourceRecords,
  relationshipMappingsFromConfig,
  relationshipMappingsToConfig,
  type RelationshipMappingDraft,
} from "./mappingDraftRelationships";
import { SourceRecordFields } from "./SourceRecordFields";

vi.mock("@/api/client", () => ({ apiFetch: vi.fn() }));

const OWNER = "6f1c2f0e-0000-4000-8000-0000000000aa";
const BROADCAST = "6f1c2f0e-0000-4000-8000-0000000000bb";

function context(): RelationshipTargetContext {
  return {
    projectId: "this-project",
    linkTypes: [],
    foreign: [],
    projects: [{ id: OWNER, name: "AcmeStats" }],
    readableProjects: [
      { id: OWNER, name: "AcmeStats" },
      { id: BROADCAST, name: "Scoreboard Cards" },
    ],
    loading: false,
    error: null,
  };
}

function entry(
  patch: Partial<RelationshipMappingDraft> = {},
): RelationshipMappingDraft {
  return {
    relationship_type: "works_for",
    source_columns: ["team_entity_id"],
    target_identity_columns: [],
    target_project_id: OWNER,
    target_entity_type: "team",
    target_identifier_namespace: "court_metrics_team_id",
    ...patch,
  };
}

async function render(node: React.ReactNode) {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  await act(async () => root.render(node));
  return {
    host,
    async unmount() {
      await act(async () => root.unmount());
      host.remove();
    },
  };
}

async function choose(select: HTMLSelectElement, value: string) {
  await act(async () => {
    select.value = value;
    select.dispatchEvent(new Event("change", { bubbles: true }));
  });
}

afterEach(() => vi.mocked(apiFetch).mockReset());

describe("record-id source columns in the saved entry", () => {
  it("sends the record kind and the other project, and drops them for value columns", () => {
    const byRecord = entry({
      source_record_entity_type: "team",
      source_record_project_id: BROADCAST,
    });
    expect(relationshipMappingsToConfig([byRecord])[0]).toMatchObject({
      source_columns: ["team_entity_id"],
      target_identifier_namespace: "court_metrics_team_id",
      source_record_entity_type: "team",
      source_record_project_id: BROADCAST,
    });
    const own = relationshipMappingsToConfig([
      entry({ source_record_entity_type: "team", source_record_project_id: null }),
    ])[0];
    expect(own.source_record_entity_type).toBe("team");
    expect(own.source_record_project_id).toBeUndefined();
    const byValue = relationshipMappingsToConfig([entry()])[0];
    expect(byValue).not.toHaveProperty("source_record_entity_type");
    expect(byValue).not.toHaveProperty("source_record_project_id");
  });

  it("round-trips a saved entry and holds back a row whose record kind is unpicked", () => {
    const [parsed] = relationshipMappingsFromConfig([
      {
        relationship_type: "works_for",
        source_columns: ["team_entity_id"],
        target_entity_type: "team",
        target_identifier_namespace: "court_metrics_team_id",
        target_project_id: OWNER,
        source_record_entity_type: "team",
      },
    ]);
    expect(readsSourceRecords(parsed)).toBe(true);
    expect(parsed.preserved).toEqual({});
    expect(
      relationshipMappingsToConfig([{ ...parsed, source_record_entity_type: "" }]),
    ).toEqual([]);
    expect(readsSourceRecords(entry())).toBe(false);
  });
});

describe("choosing what the source column holds", () => {
  it("switches a value column to record ids without loading kinds until then", async () => {
    const onChange = vi.fn();
    const view = await render(
      <SourceRecordFields
        entry={entry()}
        context={context()}
        disabled={false}
        onChange={onChange}
      />,
    );
    try {
      expect(apiFetch).not.toHaveBeenCalled();
      await choose(
        view.host.querySelector<HTMLSelectElement>(
          'select[aria-label="Source column holds"]',
        )!,
        "records",
      );
      expect(onChange).toHaveBeenCalledWith({
        source_record_entity_type: "",
        source_record_project_id: null,
      });
    } finally {
      await view.unmount();
    }
  });

  it("offers every readable project and the active kinds of the chosen one", async () => {
    vi.mocked(apiFetch).mockResolvedValue([
      { name: "team", deprecated_at: null },
      { name: "old_team", deprecated_at: "2026-01-01T00:00:00Z" },
      { name: "staff_member", deprecated_at: null },
    ]);
    const onChange = vi.fn();
    const view = await render(
      <SourceRecordFields
        entry={entry({
          source_record_entity_type: "",
          source_record_project_id: BROADCAST,
        })}
        context={context()}
        disabled={false}
        onChange={onChange}
      />,
    );
    try {
      expect(vi.mocked(apiFetch).mock.calls[0][0]).toContain(
        `project_id=${BROADCAST}`,
      );
      const project = view.host.querySelector<HTMLSelectElement>(
        'select[aria-label="Project of the named records"]',
      )!;
      expect([...project.options].map((option) => option.value)).toEqual([
        "",
        OWNER,
        BROADCAST,
      ]);
      const kind = view.host.querySelector<HTMLSelectElement>(
        'select[aria-label="Kind of the named records"]',
      )!;
      expect([...kind.options].map((option) => option.value)).toEqual([
        "",
        "staff_member",
        "team",
      ]);
      await choose(kind, "team");
      expect(onChange).toHaveBeenCalledWith({ source_record_entity_type: "team" });
      await choose(project, "");
      expect(onChange).toHaveBeenCalledWith({
        source_record_project_id: null,
        source_record_entity_type: "",
      });
      expect(view.host.textContent).toContain("counted as unresolved");
    } finally {
      await view.unmount();
    }
  });

  it("shows why the kinds could not load", async () => {
    vi.mocked(apiFetch).mockRejectedValue(new Error("Forbidden"));
    const view = await render(
      <SourceRecordFields
        entry={entry({ source_record_entity_type: "" })}
        context={context()}
        disabled={false}
        onChange={vi.fn()}
      />,
    );
    try {
      expect(view.host.querySelector('[role="alert"]')?.textContent).toBeTruthy();
    } finally {
      await view.unmount();
    }
  });
});
