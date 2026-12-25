import { createRoot } from "react-dom/client";
import { MemoryRouter } from "react-router-dom";
import { ConfirmProvider } from "../../src/providers/ConfirmProvider";
import { TabularOntologyMappingList } from "../../src/modules/tabular-ontology/TabularOntologyMappingList";
import type { TabularOntologyMapping } from "../../src/modules/tabular-ontology/api";
import "../../src/index.css";

// Isolated browser fixture: no request can reach a real API.
let failCancel = new URLSearchParams(location.search).has("error");
let cancelled = false;
window.fetch = async (input, options) => {
  const url = String(input);
  if (!url.includes("/ontology/tabular/materialization-runs/fixture-parent"))
    throw new Error(`Unexpected fixture request: ${url}`);
  if (options?.method === "POST") {
    if (failCancel) {
      failCancel = false;
      return Response.json({ detail: "Cancellation temporarily unavailable" }, { status: 503 });
    }
    cancelled = true;
  }
  return Response.json({
    id: "fixture-parent", mapping_id: "fixture-mapping", status: "completed",
    rows_processed: 140000,
    property_index: { status: cancelled ? "cancelled" : "running_v2", rows_processed: 10000, rows_total: 140000 },
  });
};
const mapping = {
  id: "fixture-mapping", name: "Index recovery", status: "active", version: 1,
  mapping_config: {},
  projector_status: {
    graph_eligible: true, policy_mode: "manual", validation_errors: [], missing_required_fields: [],
    last_run: { id: "fixture-parent", status: "completed", entity_count: 140000 },
  },
} as unknown as TabularOntologyMapping;
createRoot(document.getElementById("root")!).render(
  <MemoryRouter><ConfirmProvider>
    <TabularOntologyMappingList
      mappings={[mapping]} projectId="fixture-project" activeRun={null}
      busy={false} materializingId={null} onEdit={() => {}} onMaterialize={() => {}}
      onCancelMaterialization={() => {}} onReload={async () => {}} onError={() => {}}
    />
  </ConfirmProvider></MemoryRouter>,
);
