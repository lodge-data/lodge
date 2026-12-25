import { useEffect, useMemo, useRef, useState } from "react";
import {
  applyOperation,
  getAssetUpstreamEvidence,
  listOperationalObjects,
} from "@lodge/sdk";
import { EmbeddedNetworkPane } from "@lodge/network";

type RelatedEntity = {
  entity_id: string;
  entity_type: string;
  canonical_name?: string;
  relationship_type: string;
};

type AlertRow = {
  id: string;
  canonical_name?: string;
  state: "new" | "investigating" | "resolved";
  state_display_name: string;
  properties: Record<string, unknown>;
  related_entities: RelatedEntity[];
};

type Evidence = { nodes?: unknown[]; edges?: unknown[] };
type Filter = "active" | "all" | "resolved";
type NetworkPaneHandle = {
  command: (command: Record<string, unknown>) => Promise<unknown>;
};

const severityRank = { critical: 0, high: 1, medium: 2, low: 3 };

function related(row: AlertRow, type: string): string {
  return row.related_entities.find((item) => item.entity_type === type)?.canonical_name ?? "—";
}

function relatedId(row: AlertRow | null, type: string): string | undefined {
  return row?.related_entities.find((item) => item.entity_type === type)?.entity_id;
}

function formatNumber(value: unknown): string {
  return new Intl.NumberFormat("en-US").format(Number(value || 0));
}

function sortAlerts(items: AlertRow[]): AlertRow[] {
  return [...items].sort((left, right) => {
    const severityDifference =
      (severityRank[String(left.properties.severity) as keyof typeof severityRank] ?? 9)
      - (severityRank[String(right.properties.severity) as keyof typeof severityRank] ?? 9);
    return (
      severityDifference
      || Number(right.properties.units_at_risk || 0)
        - Number(left.properties.units_at_risk || 0)
    );
  });
}

export default function App() {
  const mapRef = useRef<NetworkPaneHandle | null>(null);
  const mapInitializedRef = useRef(false);
  const [rows, setRows] = useState<AlertRow[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [filter, setFilter] = useState<Filter>("active");
  const [loading, setLoading] = useState(true);
  const [acting, setActing] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [evidence, setEvidence] = useState<Evidence | null>(null);

  async function load(preferredId?: string) {
    const result = await listOperationalObjects({ entityType: "delivery_exception", limit: 100 });
    const items = sortAlerts(result.items as AlertRow[]);
    setRows(items);
    setSelectedId((current) => {
      const wanted = preferredId ?? current;
      if (items.some((item) => item.id === wanted)) return wanted;
      return items.find((item) => item.properties.recovery_route)?.id ?? items[0]?.id ?? null;
    });
  }

  useEffect(() => {
    load()
      .catch((reason: unknown) => {
        setError(reason instanceof Error ? reason.message : "Could not load route alerts.");
      })
      .finally(() => setLoading(false));
  }, []);

  const selected = rows.find((row) => row.id === selectedId) ?? null;
  useEffect(() => {
    if (!selectedId) {
      setEvidence(null);
      return;
    }
    getAssetUpstreamEvidence("entity", selectedId)
      .then((result: unknown) => setEvidence(result as Evidence))
      .catch(() => setEvidence(null));
  }, [selectedId]);

  const visible = useMemo(() => {
    const filtered = rows.filter((row) => {
      if (filter === "active") return row.state !== "resolved";
      if (filter === "resolved") return row.state === "resolved";
      return true;
    });
    return sortAlerts(filtered);
  }, [filter, rows]);

  const stats = useMemo(() => {
    const active = rows.filter((row) => row.state !== "resolved");
    return {
      active: active.length,
      critical: active.filter((row) => row.properties.severity === "critical").length,
      units: active.reduce((sum, row) => sum + Number(row.properties.units_at_risk || 0), 0),
      facilities: new Set(active.map((row) => related(row, "facility"))).size,
    };
  }, [rows]);

  async function syncMapSelection(selectedShipmentId?: string) {
    if (!selectedShipmentId) return;
    const initialize = !mapInitializedRef.current;
    mapInitializedRef.current = true;
    await mapRef.current?.command({
      ...(initialize ? { entity_types: ["shipment"] } : {}),
      color_mode: "object_state",
      select_entity_id: selectedShipmentId,
    });
  }

  useEffect(() => {
    void syncMapSelection(relatedId(selected, "shipment")).catch((reason: unknown) => {
      console.warn("Could not sync the selected shipment to the map.", reason);
    });
  }, [selected]);

  async function act(
    operation: string,
    success: string,
    parameters: Record<string, unknown> = {},
  ) {
    if (!selected) return;
    setActing(true);
    setError(null);
    setNotice(null);
    try {
      await applyOperation(operation, { targetEntityId: selected.id, parameters });
      await load(selected.id);
      await mapRef.current?.command({ refresh_live: true });
      setFilter(operation === "resolve_exception" ? "all" : "active");
      setNotice(success);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "The action could not be completed.");
    } finally {
      setActing(false);
    }
  }

  async function replay() {
    if (!selected) return;
    let reopened = false;
    setActing(true);
    setError(null);
    setNotice(null);
    try {
      await applyOperation("reopen_exception", { targetEntityId: selected.id, parameters: {} });
      reopened = true;
      await applyOperation("restore_original_route", { targetEntityId: selected.id, parameters: {} });
      await load(selected.id);
      await mapRef.current?.command({ refresh_live: true });
      setFilter("active");
      setNotice("Scenario reset to the disrupted carrier route. Reroute it to compare the approved recovery road plan.");
    } catch (reason) {
      if (reopened) {
        await load(selected.id);
        await mapRef.current?.command({ refresh_live: true });
        setFilter("active");
        setError("The alert reopened, but the disrupted route could not be restored. Select Restore disrupted route to retry.");
      } else {
        setError(reason instanceof Error ? reason.message : "The scenario could not be reset.");
      }
    } finally {
      setActing(false);
    }
  }

  if (loading) return <main className="loading">Loading the logistics network…</main>;
  if (error && rows.length === 0) return <main className="loading error" role="alert">{error}</main>;

  return (
    <main className="app-shell">
      <section className="status-strip" aria-label="Current logistics risk">
        <div><strong>{stats.active}</strong><span>Active alerts</span></div>
        <div><strong>{stats.critical}</strong><span>Critical routes</span></div>
        <div><strong>{formatNumber(stats.units)}</strong><span>Units exposed</span></div>
        <div><strong>{stats.facilities}</strong><span>Facilities impacted</span></div>
      </section>

      <section className="map-workbench">
        <div className="map-panel">
          <div className="map-toolbar">
            <strong>Live delivery alert map</strong>
            <div className="filter-group" aria-label="Filter alerts">
              {(["active", "all", "resolved"] as Filter[]).map((value) => (
                <button key={value} className={filter === value ? "active" : ""} onClick={() => setFilter(value)}>
                  {value[0].toUpperCase() + value.slice(1)}
                </button>
              ))}
            </div>
          </div>
          <div className="map" aria-label="Embedded Lodge map of delivery alerts">
            <EmbeddedNetworkPane
              ref={mapRef}
              className="native-map"
              lockView
              controls={{
                all: false,
                status: true,
                search: true,
                inspector: true,
                styling: true,
                contextActions: true,
              }}
              initialView={{
                graphs: [{
                  kind: "ontology",
                  view: "geographic",
                  geo_map_mode: "points",
                  geo_show_labels: true,
                  geo_show_relationships: false,
                  geo_camera: {
                    longitude: -100.5,
                    latitude: 36.5,
                    zoom: 3.4,
                    pitch: 0,
                    bearing: 0,
                  },
                }],
                pane_states: [{
                  filters: {
                    entity_types: ["shipment"],
                    max_nodes: 100,
                  },
                  color_mode: "object_state",
                }],
              }}
            />
            {notice && <div className="map-notice" role="status">{notice}</div>}
          </div>
        </div>

        <aside className="inspector">
          {selected ? <>
            <div className="inspector-head">
              <div><span>{String(selected.properties.exception_id)}</span><h2>{String(selected.properties.alert_kind)}</h2></div>
              <span className={`state state-${selected.state}`}>{selected.state_display_name}</span>
            </div>
            <div className="route-title"><strong>{related(selected, "supplier")}</strong><span>→</span><strong>{related(selected, "facility")}</strong></div>
            {error && <p className="action-error" role="alert">{error}</p>}
            <div className="actions">
              {selected.state === "new" && selected.properties.recovery_route && <button disabled={acting} onClick={() => act("dispatch_recovery_route", "Recovery route dispatched. The selected road plan, drive time, delay, and production exposure now use the El Paso cross-dock.")}>Reroute via El Paso</button>}
              {selected.state === "investigating" && selected.properties.baseline_route && <button className="secondary" disabled={acting} onClick={() => act("restore_original_route", "Reroute reversed. The disrupted carrier route and original exposure are restored.")}>Restore disrupted route</button>}
              {selected.state === "investigating" && <button disabled={acting} onClick={() => act("resolve_exception", `${selected.properties.exception_id} cleared. The recovery road plan remains in place and exposure totals are cleared.`)}>Resolve alert</button>}
              {selected.state === "resolved" && <button disabled={acting} onClick={replay}>Replay scenario</button>}
            </div>
            <dl className="facts">
              <div><dt>Shipment</dt><dd>{String(selected.properties.part_name)}</dd></div>
              <div><dt>Route plan</dt><dd>{String(selected.properties.route_plan_name || "Carrier route")}</dd></div>
              <div><dt>Drive time</dt><dd>{String(selected.properties.route_eta_hours)} hours</dd></div>
              <div><dt>Route distance</dt><dd>{formatNumber(selected.properties.route_distance_miles)} mi</dd></div>
              <div><dt>Projected delay</dt><dd>{String(selected.properties.delay_hours)} hours</dd></div>
              <div><dt>Units exposed</dt><dd>{formatNumber(selected.properties.units_at_risk)}</dd></div>
              <div><dt>Owner</dt><dd>{String(selected.properties.owner)}</dd></div>
            </dl>
            <section className="detail"><h3>What happened</h3><p>{String(selected.properties.reason)}</p></section>
            <section className="detail source-detail"><h3>Evidence</h3><p>Delivery exception linked to its shipment, supplier, receiving facility, and approved road plan.</p><span>{evidence?.edges?.length ?? 0} lineage links · {String(selected.properties.geometry_source)}</span></section>
            {selected.properties.latest_note && <section className="detail"><h3>Latest action</h3><p>{String(selected.properties.latest_note)}</p></section>}
          </> : <p className="empty">Select an alert on the map.</p>}
        </aside>
      </section>

      <section className="alert-rail" aria-label="Route alert queue">
        <div className="rail-head"><span>Alert</span><span>Route</span><span>Exposure</span><span>Delay</span><span>Status</span></div>
        {visible.map((row) => (
          <button key={row.id} className={`alert-row ${row.id === selectedId ? "selected" : ""}`} onClick={() => setSelectedId(row.id)}>
            <span><strong>{String(row.properties.exception_id)}</strong><small>{String(row.properties.alert_kind)}</small></span>
            <span>{related(row, "supplier")} → {related(row, "facility")}</span><span>{formatNumber(row.properties.units_at_risk)} units</span>
            <span>{String(row.properties.delay_hours)}h</span><span className={`state state-${row.state}`}>{row.state_display_name}</span>
          </button>
        ))}
      </section>
    </main>
  );
}
