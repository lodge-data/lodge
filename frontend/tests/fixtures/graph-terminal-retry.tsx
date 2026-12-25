import { useState } from "react";
import { createRoot } from "react-dom/client";
import { useNetworkData } from "../../src/modules/network-analysis/useNetworkData";
import { useCompactGraphLoading } from "../../src/modules/network-analysis/useCompactGraphLoading";
import { CompactOntologyStatusOverlays } from "../../src/modules/network-analysis/CompactOntologyStatusOverlays";
import type { NetworkRenderStats } from "../../src/modules/network-analysis/BinaryGpuNetworkCanvas";
import "../../src/index.css";

// Browser routes supply every API response; no fixture requests reach a backend.
// This standalone browser entrypoint renders the component directly.
// eslint-disable-next-line react-refresh/only-export-components
function Fixture() {
  const data = useNetworkData("fixture-project");
  const [renderStats, setRenderStats] = useState<NetworkRenderStats | null>(null);
  const status = useCompactGraphLoading({
    ...data, projectId: "fixture-project", renderStats, setRenderStats,
  });
  return <div style={{ position: "relative", height: 400 }}>
    <CompactOntologyStatusOverlays {...status} pickMode={null}
      error={data.error} meta={data.meta} renderStats={renderStats}
      recomputeProjection={data.recomputeProjection} />
    <button onClick={() => void data.loadFullProjection()}>Load full graph</button>
  </div>;
}
createRoot(document.getElementById("root")!).render(<Fixture />);
