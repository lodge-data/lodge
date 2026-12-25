import { createRoot } from "react-dom/client";
import { useState } from "react";
import { GeoTemporalController } from "../../src/modules/network-analysis/geo/GeoTemporalController";
import { useGeoTemporalController } from "../../src/modules/network-analysis/geo/useGeoTemporalController";
import { useGeoTimelineControls } from "../../src/modules/network-analysis/geo/useGeoTimelineControls";
import "../../src/index.css";

const at = (year: number) => Date.UTC(year, 0, 1) / 1000;
export function Proof() {
  const [allTime, setAllTime] = useState(true);
  const [collapsed, setCollapsed] = useState(false);
  const [domain, setDomain] = useState<readonly [number, number] | null>(null);
  const [project, setProject] = useState("first-project");
  const controller = useGeoTemporalController();
  const map = useGeoTimelineControls(project, controller, allTime, setAllTime, domain);
  return <main style={{ width: 640, padding: 20 }}>
    <h1>Map timeline verification</h1>
    <div className="flex flex-wrap gap-3 py-4">
      <button onClick={() => setDomain([at(2010), at(2020)])}>Load relationships</button>
      <button onClick={() => map.onRecordedTimeDomain([at(1995), at(2022)])}>Load earlier history</button>
      <button onClick={() => setProject("second-project")}>Switch project</button>
      <button onClick={() => { setDomain([at(2015), at(2015)]); map.onRecordedTimeDomain(null); setAllTime(true); }}>Single instant</button>
      <button onClick={() => controller.enterSimulation({ actionEntityId: "planned-route", label: "Test plan", courses: [], startEpochSeconds: at(2030), endEpochSeconds: at(2031) })}>Enter simulation</button>
    </div>
    <GeoTemporalController controller={map.controls} allTime={map.allTimeControl}
      collapsed={collapsed} onCollapsedChange={setCollapsed} />
    <section aria-label="Debug clock">
      <output aria-label="Query clock">{JSON.stringify(controller.selection)}</output>
      <output aria-label="Persisted clock">{JSON.stringify(controller.getPersistedSelection())}</output>
    </section>
  </main>;
}
createRoot(document.getElementById("root")!).render(<Proof />);
