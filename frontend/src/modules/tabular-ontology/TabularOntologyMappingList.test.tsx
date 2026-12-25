import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { ConfirmProvider } from "@/providers/ConfirmProvider";
import { TabularOntologyMappingList } from "./TabularOntologyMappingList";
import type { TabularOntologyMapping, TabularOntologyRun } from "./api";

describe("mapping list active child controls", () => {
  it.each(["queued_v2", "running_v2", "stalled_v2", "completed"])(
    "renders cancellation only for active child %s after its parent completes",
    (status) => {
      const markup = renderToStaticMarkup(
        <MemoryRouter><ConfirmProvider>
          <TabularOntologyMappingList
            mappings={[{ id: "mapping", name: "Mapping", status: "active", mapping_config: {} } as TabularOntologyMapping]}
            projectId="project" busy={false} materializingId={null}
            activeRun={{ id: "parent", mapping_id: "mapping", status: "completed", rows_processed: 140000, property_index: { status, rows_processed: 10000, rows_total: 140000 } } as TabularOntologyRun}
            onEdit={vi.fn()} onMaterialize={vi.fn()} onCancelMaterialization={vi.fn()}
            onReload={async () => {}} onError={vi.fn()} canManage
          />
        </ConfirmProvider></MemoryRouter>,
      );
      if (status === "completed") expect(markup).not.toContain('aria-label="Cancel materialization"');
      else {
        expect(markup).toContain('aria-label="Cancel materialization"');
        expect(markup).toContain("10,000 / 140,000 indexed");
      }
    },
  );
});

describe("mapping list for a project member", () => {
  it("shows the mapping summary but no control or run read the member would be refused", () => {
    const markup = renderToStaticMarkup(
      <MemoryRouter><ConfirmProvider>
        <TabularOntologyMappingList
          mappings={[{ id: "mapping", name: "Assumptions", status: "active", version: 2, mapping_config: { entity_type: "assumption" } } as unknown as TabularOntologyMapping]}
          projectId="project" busy={false} materializingId={null}
          activeRun={{ id: "run", mapping_id: "mapping", status: "running", rows_processed: 10 } as TabularOntologyRun}
          onEdit={vi.fn()} onMaterialize={vi.fn()} onCancelMaterialization={vi.fn()}
          onReload={async () => {}} onError={vi.fn()} canManage={false}
        />
      </ConfirmProvider></MemoryRouter>,
    );
    expect(markup).toContain("Assumptions");
    expect(markup).not.toContain("Edit as draft");
    expect(markup).not.toContain("Materialize now");
    expect(markup).not.toContain('aria-label="Cancel materialization"');
  });
});
