import { useState } from "react";
import { createRoot } from "react-dom/client";
import { Toaster } from "sonner";
import { setApiFetchTransport } from "../../src/api/client";
import type { EntityResolutionDecision } from "../../src/modules/admin/entityResolutionTypes";
import { ResolutionRunPanel } from "../../src/modules/ontology-studio/ResolutionRunPanel";
import { ConfirmProvider } from "../../src/providers/ConfirmProvider";
import "../../src/index.css";

const decision: EntityResolutionDecision = {
  id: "a0000157-0000-4000-a000-000000000157",
  entity_type_name: "review_test",
  source_entity_id: "a0000163-0000-4000-a000-000000000163",
  candidate_entity_id: "a0000161-0000-4000-9000-000000000161",
  source_entity_snapshot: { canonical_name: "Protected source record" },
  candidate_entity_snapshot: { canonical_name: "Candidate record" },
  source_kind: "embedding",
  evidence_label: "Protected model evidence",
  evidence_value: "Complete original evidence",
  status: "proposed",
  protected: false,
  winner_entity_id: null,
  decision_note: null,
  predicted_outcome: "same_entity",
  predicted_confidence: 0.93,
  prediction_metadata: { complete: true },
  resolved_outcome: null,
  resolution_disposition: null,
  reversible: false,
};
const proof = { posts: 0, unexpected: [] as string[] };
Object.assign(window, { reviewProof: proof });
let mode = "withheld";
let committed = false;

// Every response is controlled test data; no request reaches a backend.
setApiFetchTransport(async (path, init) => {
  if (path.startsWith("/ontology/entities/")) {
    return Response.json({ canonical_name: "Protected source record", properties: {} });
  }
  if (path.startsWith("/admin/entity-resolution-decisions")) {
    if (init.method === "POST") {
      proof.posts++;
      if (mode === "denied") {
        return Response.json({ detail: "Review access changed" }, { status: 403 });
      }
      committed = true;
      const action = path.endsWith("/reject") ? "reject" : "accept";
      return Response.json(mode === "withheld" ? {
        type: "committed_action", decision_id: decision.id, action, results_withheld: true,
      } : action === "reject" ? decision : { decision });
    }
    if (committed && mode === "withheld") {
      return Response.json({ detail: "Result details are restricted" }, { status: 403 });
    }
    return Response.json(committed ? [] : [decision]);
  }
  proof.unexpected.push(path);
  return Response.json({ detail: "Unexpected fixture request" }, { status: 500 });
});

// eslint-disable-next-line react-refresh/only-export-components
function Fixture() {
  const [key, setKey] = useState(0);
  const [refresh, setRefresh] = useState(0);
  return <ConfirmProvider>
    <div className="flex h-screen min-w-0 flex-col">
      <div className="flex shrink-0 gap-3 p-2">
        {["withheld", "readable", "denied"].map((next) => <button key={next} onClick={() => {
          mode = next;
          committed = false;
          proof.posts = 0;
          proof.unexpected = [];
          setKey((value) => value + 1);
        }}>{next}</button>)}
      </div>
      <div className="min-h-0 flex-1">
        <ResolutionRunPanel key={key} view="decisions" projectId="review-project"
          entityTypeName="review_test" entityTypeLabel="Review records" contract={null}
          refreshToken={refresh} activity={{ status: "ready", pendingByType: { review_test: 1 }, activeRunByType: {} }}
          onRefreshActivity={() => {}} onChanged={() => setRefresh((value) => value + 1)} onNewRun={() => {}} />
      </div>
    </div>
    <Toaster />
  </ConfirmProvider>;
}
createRoot(document.getElementById("root")!).render(<Fixture />);
