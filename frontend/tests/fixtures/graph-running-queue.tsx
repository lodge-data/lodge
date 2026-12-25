import { createRoot } from "react-dom/client";
import { AssetGraphExecutionQueue } from "../../src/modules/admin/assetsRuntime/AssetGraphExecutionQueue";
import "../../src/index.css";

// Isolated browser fixture: never forward requests to a real backend.
let status = "running";
let failCancel = new URLSearchParams(location.search).has("error");
window.fetch = async (input, options) => {
  const url = new URL(String(input), location.origin);
  const path = "/api/admin/assets/executions";
  if (url.pathname === `${path}/fixture-execution/cancel` && options?.method === "POST") {
    if (failCancel) {
      failCancel = false;
      return Response.json({ detail: "Cancellation temporarily unavailable" }, { status: 503 });
    }
    status = "cancelled";
    return Response.json({ status });
  }
  if (url.pathname !== path || (options?.method && options.method !== "GET")) {
    throw new Error(`Unexpected fixture request: ${url}`);
  }
  return Response.json({ total: 1, truncated: false, rows: [{
    id: "fixture-execution", asset_key: "network_graph_projection",
    partition_key: "fixture-project", source: "manual", status, attempts: 1,
    max_attempts: 3, next_attempt_at: "2026-01-01T00:00:00Z", dead_lettered_at: null,
    last_error: null, last_started_at: "2026-01-01T00:00:00Z", last_finished_at: null,
    created_at: "2026-01-01T00:00:00Z", retryable: status === "cancelled",
    cancellable: status === "running",
  }] });
};
createRoot(document.getElementById("root")!).render(<AssetGraphExecutionQueue />);
