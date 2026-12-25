import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { ActiveWorkEntry } from "@/hooks/useProjectActiveWork";
import { OntologyStudioNav } from "./OntologyStudioNav";
import type { StudioMode } from "./api";

function work(
  kind: string,
  status = "running",
  workspaceId: string | null = null,
): ActiveWorkEntry {
  return {
    id: `${kind}:run`,
    kind,
    status,
    workspace_id: workspaceId,
    workspace_kind: "ontology",
    label: "Customer records",
    at: "2026-09-30T12:00:00Z",
    resource_id: null,
  };
}

/** True when one element carries every attribute, in any order. */
function hasElement(html: string, ...attributes: string[]) {
  return [...html.matchAll(/<[a-z]+\b[^>]*>/g)].some(([tag]) =>
    attributes.every((attribute) => tag.includes(attribute)),
  );
}

function render(items: ActiveWorkEntry[], mode: StudioMode = "build") {
  return renderToStaticMarkup(
    <OntologyStudioNav
      mode={mode}
      section={
        mode === "build" ? "schema" : mode === "explore" ? "runtime" : "actions"
      }
      workspaceId="studio-1"
      activeWork={items}
      pendingApprovalCount={
        items.filter((item) => item.status === "pending_approval").length
      }
      curationCounts={null}
      validationErrors={0}
      onMode={() => undefined}
      onNavigate={() => undefined}
    />,
  );
}

describe("Ontology Studio activity navigation", () => {
  it("places Explore before Build and Operate and marks the selected mode", () => {
    const html = render([]);
    expect(html.indexOf('aria-label="Explore"')).toBeLessThan(
      html.indexOf('aria-label="Design"'),
    );
    expect(html.indexOf('aria-label="Design"')).toBeLessThan(
      html.indexOf('aria-label="Operate"'),
    );
    expect(html).toContain('aria-pressed="true" aria-label="Design"');
    expect(render([], "operate")).toContain(
      'aria-pressed="true" aria-label="Operate"',
    );
  });
  it("maps each tab activity kind to its owning section", () => {
    for (const [kind, section] of [
      ["ontology_resolution", "Duplicates"],
      ["ontology_extraction", "Pull from files"],
      ["ontology_projection", "Pull from files"],
      ["ontology_operation", "Explore"],
    ] as const) {
      const item = work(kind);
      expect(
        render([item], section === "Explore" ? "explore" : "build"),
      ).toContain(`aria-label="${section} · Running: Customer records"`);
    }
  });

  it("highlights Build and Resolution even when Schema is selected", () => {
    const html = render([work("ontology_resolution")]);
    expect(html).toContain('aria-label="Design · Running: Customer records"');
    expect(html).toContain(
      'aria-label="Duplicates · Running: Customer records"',
    );
    expect(html.match(/animate-spin/g)).toHaveLength(2);
    expect(hasElement(html, 'aria-current="page"', 'aria-label="Blueprint"')).toBe(
      true,
    );
  });

  it("shows the Build indicator while Operate hides the Build rail", () => {
    const html = render([work("ontology_resolution")], "operate");
    expect(html).toContain('aria-label="Design · Running: Customer records"');
    expect(html).not.toContain('aria-label="Resolution');
  });

  it("shows approval and output review without claiming execution", () => {
    const html = render(
      [
        work("ontology_operation", "pending_approval"),
        work("ontology_operation", "pending_output_review"),
      ],
      "explore",
    );
    expect(html).toContain(
      'aria-label="Explore · Needs approval: Customer records · Needs approval: Customer records"',
    );
    expect(html).toContain("text-amber-700");
    expect(html).not.toContain("animate-spin");
    expect(html).not.toContain("Running:");
  });

  it("keeps queued, paused, and approved work visible without a spinner", () => {
    for (const status of ["queued", "paused", "approved"]) {
      const html = render([work("ontology_resolution", status)]);
      expect(html).toContain("ring-selection-border-strong");
      expect(html).not.toContain("animate-spin");
      expect(html).not.toContain("Running:");
    }
  });

  it("does not highlight unrelated workspaces, kinds, or idle sections", () => {
    const html = render([
      work("ontology_resolution", "running", "studio-2"),
      { ...work("ontology_resolution"), workspace_kind: "workflow_automation" },
    ]);
    expect(html).not.toContain("ring-selection-border-strong");
    expect(html).not.toContain("animate-spin");
    expect(render([])).not.toContain("ring-selection-border-strong");
  });

  it("clears the section highlight when active work disappears", () => {
    expect(render([work("ontology_resolution")])).toContain(
      'aria-label="Duplicates · Running:',
    );
    expect(render([])).toContain('aria-label="Duplicates"');
    expect(render([])).not.toContain("Running:");
  });
});

it("keeps the Explore browser full width and limits Operate to actions and automations", () => {
  const explore = render([], "explore");
  expect(explore).toContain('aria-pressed="true" aria-label="Explore"');
  expect(explore).not.toContain('aria-label="Data Map sections"');
  const operate = render([], "operate");
  expect(operate).toContain('aria-label="Actions"');
  expect(operate).toContain('aria-label="Automations"');
  expect(operate).not.toContain('aria-label="Data"');
});
