// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { setApiFetchTransport } from "@/api/client";
import type { EntityResolutionDecision } from "@/modules/admin/entityResolutionTypes";
import { PROJECT_SCOPE, type ResolutionRunScopeChoice } from "./crossProjectResolution";
import { ResolutionDecisionDetailDialog } from "./ResolutionDecisionDetailDialog";
import { ResolutionDecisionTable } from "./ResolutionDecisionTable";
import { ResolutionRunScope } from "./ResolutionRunScope";

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

let root: Root;
let host: HTMLDivElement;
let requests: string[];

const projects = [{ id: "acmestats", name: "AcmeStats" }];
const cross = {
  id: "decision-1",
  entity_type_name: "person",
  source_entity_id: "io-ana",
  candidate_entity_id: "acme-ana",
  source_entity_snapshot: { canonical_name: "Ana Ruiz" },
  candidate_entity_snapshot: { canonical_name: "Ana Ruiz" },
  source_kind: "cross_project_link",
  evidence_label: "cross_project_name_match",
  evidence_value: "name similarity 1.00",
  status: "proposed",
  protected: false,
  winner_entity_id: null,
  decision_note: null,
  predicted_outcome: "insufficient_context",
  predicted_confidence: 0.4,
  prediction_metadata: { target_project_id: "acmestats", link_relationship_type: "same_person_as" },
  resolved_outcome: null,
  resolution_disposition: null,
  reversible: false,
} as EntityResolutionDecision;
const local = {
  ...cross,
  id: "decision-2",
  source_kind: "name_trigram",
  evidence_label: "name_trigram",
  prediction_metadata: {},
} as EntityResolutionDecision;

beforeEach(() => {
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  requests = [];
  setApiFetchTransport(async (path) => {
    requests.push(path);
    if (path === "/projects") {
      return Response.json([
        { id: "io", name: "Internal Operations", tenant_id: "org", effective_capabilities: [] },
        {
          id: "acmestats",
          name: "AcmeStats",
          tenant_id: "org",
          effective_capabilities: ["ontology.data.read"],
        },
        // Another organization's project is never offered, readable or not.
        {
          id: "elsewhere",
          name: "Elsewhere",
          tenant_id: "other",
          effective_capabilities: ["ontology.data.read"],
        },
      ]);
    }
    if (path.startsWith("/admin/relationship-types")) {
      return Response.json([
        {
          id: "t1", name: "same_person_as", display_name: "Same person as",
          from_entity_type: "person", to_entity_type: "person",
          from_type_project_id: null, to_type_project_id: "acmestats", deprecated_at: null,
        },
        {
          id: "t2", name: "plays_for", display_name: "Plays for",
          from_entity_type: "person", to_entity_type: "team",
          from_type_project_id: null, to_type_project_id: null, deprecated_at: null,
        },
      ]);
    }
    return Response.json({ id: "profile" });
  });
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
  setApiFetchTransport(null);
});

async function settle() {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
}

it("names the other project on cross-project rows only", () => {
  act(() =>
    root.render(
      <ResolutionDecisionTable
        decisions={[cross, local]}
        projects={projects}
        loading={false}
        error={null}
        decisionStatus="proposed"
        onSelect={() => undefined}
      />,
    ),
  );
  const targets = host.querySelectorAll('[data-testid="cross-project-target"]');
  expect([...targets].map((node) => node.textContent)).toEqual(["In AcmeStats"]);
  expect(host.textContent).toContain("Cross-project match");
});

it("says how a reviewed cross-project row ended", () => {
  const linked = { ...cross, status: "rejected", resolved_outcome: "same_entity" } as EntityResolutionDecision;
  const distinct = { ...cross, id: "decision-3", status: "rejected", resolved_outcome: "distinct" } as EntityResolutionDecision;
  act(() =>
    root.render(
      <ResolutionDecisionTable
        decisions={[linked, distinct]}
        projects={projects}
        loading={false}
        error={null}
        decisionStatus="rejected"
        onSelect={() => undefined}
      />,
    ),
  );
  const evidence = [...host.querySelectorAll("tbody tr")].map(
    (row) => row.querySelectorAll("td")[2]?.textContent,
  );
  expect(evidence).toEqual(["Linked in AcmeStats", "Not the same"]);
});

it("offers link and not-the-same for a cross-project decision and reads the target in its project", async () => {
  const onDecide = vi.fn();
  act(() =>
    root.render(
      <ResolutionDecisionDetailDialog
        decision={cross}
        projectId="io"
        projects={projects}
        busy={false}
        onClose={() => undefined}
        onDecide={onDecide}
        onRepair={() => undefined}
      />,
    ),
  );
  await settle();
  const buttons = [...document.body.querySelectorAll("button")].map((b) => b.textContent);
  expect(buttons).toContain("Link to AcmeStats");
  expect(buttons).toContain("Not the same");
  expect(buttons.some((text) => text?.includes("Merge"))).toBe(false);
  expect(document.body.textContent).toContain("Right entity · in AcmeStats");
  expect(requests).toContain(
    "/ontology/entities/acme-ana?project_id=acmestats&relationship_limit=1000&facet_limit=2000",
  );
  expect(requests).toContain(
    "/ontology/entities/io-ana?project_id=io&relationship_limit=1000&facet_limit=2000",
  );

  const link = [...document.body.querySelectorAll("button")].find(
    (b) => b.textContent === "Link to AcmeStats",
  );
  act(() => link?.click());
  const reject = [...document.body.querySelectorAll("button")].find(
    (b) => b.textContent === "Not the same",
  );
  act(() => reject?.click());
  expect(onDecide.mock.calls.map(([, choice]) => choice)).toEqual(["link", "reject"]);
});

it("keeps the merge choices for an ordinary decision", async () => {
  act(() =>
    root.render(
      <ResolutionDecisionDetailDialog
        decision={local}
        projectId="io"
        projects={projects}
        busy={false}
        onClose={() => undefined}
        onDecide={() => undefined}
        onRepair={() => undefined}
      />,
    ),
  );
  await settle();
  const buttons = [...document.body.querySelectorAll("button")].map((b) => b.textContent);
  expect(buttons).toContain("Merge, keep left");
  expect(buttons).not.toContain("Not the same");
});

it("starts a run against another project with a matching link kind", async () => {
  let scope: ResolutionRunScopeChoice = PROJECT_SCOPE;
  const render = () =>
    root.render(
      <ResolutionRunScope
        mode="run"
        projectId="io"
        entityTypeName="person"
        entityTypeLabel="Person"
        scope={scope}
        onScopeChange={(next) => {
          scope = next;
          act(render);
        }}
      />,
    );
  act(render);
  const other = [...host.querySelectorAll('input[type="radio"]')][1] as HTMLInputElement;
  act(() => other.click());
  await settle();

  const project = host.querySelector('select[aria-label="Other project"]') as HTMLSelectElement;
  expect([...project.options].map((o) => o.textContent)).toEqual([
    "Choose a project",
    "AcmeStats",
  ]);
  act(() => {
    project.value = "acmestats";
    project.dispatchEvent(new Event("change", { bubbles: true }));
  });
  const kind = host.querySelector('select[aria-label="Link kind"]') as HTMLSelectElement;
  expect([...kind.options].map((o) => o.value)).toEqual(["", "same_person_as"]);
  act(() => {
    kind.value = "same_person_as";
    kind.dispatchEvent(new Event("change", { bubbles: true }));
  });

  expect(scope).toEqual({
    other: true,
    targetProjectId: "acmestats",
    targetProjectName: "AcmeStats",
    linkRelationshipType: "same_person_as",
    linkLabel: "Same person as",
  });
});

it("does not offer another project when editing a setup", () => {
  act(() =>
    root.render(
      <ResolutionRunScope
        mode="edit"
        projectId="io"
        entityTypeName="person"
        entityTypeLabel="Person"
        scope={PROJECT_SCOPE}
        onScopeChange={() => undefined}
      />,
    ),
  );
  expect(host.querySelectorAll('input[type="radio"]')).toHaveLength(1);
  expect(requests).toEqual([]);
});
