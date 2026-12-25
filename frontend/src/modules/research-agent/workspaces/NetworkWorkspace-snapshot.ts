/**
 * Pure snapshot helpers for ``NetworkWorkspace``: parsing/normalising
 * the persisted payload (``initialData`` / ``settings_json``) into the
 * canonical ``NetworkSnapshot`` shape, and serialising it back for
 * ``pushSnapshot`` / workspace-settings persistence. See
 * ``NetworkWorkspace.tsx`` for how these are wired into the component.
 */

import type { NetworkSourceSelection } from "@/modules/network-analysis/DatasetSwitcher";
import { MAX_GRAPHS, UUID_RE } from "@/modules/network-analysis/graphsUrl";
import { restoredNodeSizeCommand } from "@/modules/network-analysis/nodeSize";
import {
  parseGeoTemporalSelection,
  serialiseGeoTemporalSelection,
} from "@/modules/network-analysis/geo/geoTemporal";
import { parseGeoSpaceTimeSearchRef } from "@/modules/network-analysis/geo/geoSpaceTimeSearchRef";
import { boundGeoAnnotationsForSnapshot as boundAnnotations } from "./networkAnnotationSnapshot";
import {
  boundDrawnZonesForSnapshot,
  boundGeoRegionForSnapshot,
  SNAPSHOT_GEO_REGION_KEY,
  SNAPSHOT_GEO_REGION_OMITTED_KEY,
} from "./networkGeoSnapshot";
export {
  boundGeoRegionForSnapshot,
  SNAPSHOT_GEO_REGION_KEY,
  SNAPSHOT_GEO_REGION_MAX_VERTICES,
  SNAPSHOT_GEO_REGION_OMITTED_KEY,
} from "./networkGeoSnapshot";
import {
  normaliseNetworkSituation,
  type NetworkSituation,
} from "./networkSituation";
export type { NetworkSituation } from "./networkSituation";

/** Snapshot/seed payload the workspace reads from ``initialData``
 *  and writes via ``pushSnapshot``. ``graphs`` is the canonical form;
 *  ``pane_states`` is parallel to ``graphs`` and carries each pane's
 *  current filters/selection/visuals so close+reopen rehydrates the
 *  exact view. The legacy shape (``source`` + ``mapping_id``) is
 *  accepted on read so conversations seeded before this component
 *  was refactored still resume correctly. */
export interface NetworkSnapshot {
  workspace_id: string | null;
  graphs: NetworkSourceSelection[];
  /** Parallel to ``graphs`` — per-index pane state. Keys mirror the
   *  ``getState()`` output from ``NetworkPaneHandle``; missing keys
   *  default the pane to its built-in defaults on rehydrate. */
  pane_states: (Record<string, unknown> | null)[];
  situation: NetworkSituation | null;
  situation_dismissed: boolean;
}

export interface NetworkWorkspaceRow {
  id: string;
  name: string;
  settings_json?: Record<string, unknown> | null;
}

export function hasSnapshotViewState(
  data: Record<string, unknown> | null,
): boolean {
  if (!data) return false;
  if (Array.isArray(data.graphs) && data.graphs.length > 0) return true;
  if (Array.isArray(data.pane_states) && data.pane_states.length > 0) {
    return true;
  }
  if (data.source === "mapping") return true;
  return false;
}

function isValidSource(value: unknown): value is NetworkSourceSelection {
  if (!value || typeof value !== "object") return false;
  const v = value as Record<string, unknown>;
  if (v.kind === "ontology") return true;
  if (v.kind === "mapping" || v.kind === "publication") {
    // ``id`` flows directly into API paths (e.g. ``/network/mappings/{id}/graph``).
    // Match the URL parser's UUID gate so a malformed id from a stale
    // snapshot or a crafted agent command doesn't reach the network.
    return typeof v.id === "string" && UUID_RE.test(v.id);
  }
  return false;
}

/** Cap name fields so a pathological display_name / label in the
 *  payload can't inflate snapshot size. Matches typical DB column
 *  bounds and is generous for human-readable labels. */
const NAME_MAX_LEN = 512;

export function safeName(value: unknown): string {
  return typeof value === "string" ? value.slice(0, NAME_MAX_LEN) : "";
}

export function normaliseSources(raw: unknown): NetworkSourceSelection[] {
  if (!Array.isArray(raw)) return [];
  const out: NetworkSourceSelection[] = [];
  for (const entry of raw.slice(0, MAX_GRAPHS)) {
    if (!isValidSource(entry)) continue;
    if (entry.kind === "ontology") {
      // The pane's view mode rides on the source object, so it
      // survives both persistence paths and arrives through the
      // agent's ``source_spec`` when a pane is opened or replaced
      // directly in a physical view. Anything other than a known
      // physical-view token is relational.
      const view = (entry as { view?: unknown }).view;
      out.push(
        view === "geographic" || view === "spatial"
          ? { kind: "ontology", view }
          : { kind: "ontology" },
      );
    } else if (entry.kind === "mapping") {
      out.push({
        kind: "mapping",
        id: entry.id,
        name: safeName(entry.name),
      });
    } else {
      // Preserve source_kind when present so the pane router can
      // dispatch directly without an extra detail fetch. Old
      // snapshots stored before the discriminator was plumbed
      // through have no value — the router resolves it lazily.
      const raw = (entry as { source_kind?: unknown }).source_kind;
      const sourceKind =
        raw === "mapping" || raw === "entities" ? raw : undefined;
      out.push({
        kind: "publication",
        id: entry.id,
        name: safeName(entry.name),
        ...(sourceKind ? { source_kind: sourceKind } : {}),
      });
    }
  }
  return out;
}

function normalisePaneStates(
  raw: unknown,
  paneCount: number,
): (Record<string, unknown> | null)[] {
  const out: (Record<string, unknown> | null)[] = new Array(paneCount).fill(
    null,
  );
  if (!Array.isArray(raw)) return out;
  for (let i = 0; i < paneCount; i += 1) {
    const entry = raw[i];
    if (entry && typeof entry === "object") {
      out[i] = entry as Record<string, unknown>;
    }
  }
  return out;
}

export function parseSnapshot(
  data: Record<string, unknown> | null | undefined,
): NetworkSnapshot {
  // Workspace id flows straight into ``/network/workspaces/{id}``;
  // apply the same UUID gate we use for every other id so a malformed
  // snapshot can't hit the network with an arbitrary path segment.
  const workspace_id =
    typeof data?.workspace_id === "string" && UUID_RE.test(data.workspace_id)
      ? data.workspace_id
      : null;

  const graphs = normaliseSources(data?.graphs);
  if (graphs.length > 0) {
    return {
      workspace_id,
      graphs,
      pane_states: normalisePaneStates(data?.pane_states, graphs.length),
      situation: normaliseNetworkSituation(data?.situation),
      situation_dismissed: data?.situation_dismissed === true,
    };
  }

  if (
    data?.source === "mapping" &&
    typeof data.mapping_id === "string" &&
    UUID_RE.test(data.mapping_id)
  ) {
    const pubId =
      typeof data.publication_id === "string" &&
      UUID_RE.test(data.publication_id)
        ? data.publication_id
        : null;
    const name = safeName(data.name);
    if (data.kind === "publication" && pubId) {
      return {
        workspace_id,
        graphs: [{ kind: "publication", id: pubId, name }],
        pane_states: normalisePaneStates(data?.pane_states, 1),
        situation: normaliseNetworkSituation(data?.situation),
        situation_dismissed: data?.situation_dismissed === true,
      };
    }
    return {
      workspace_id,
      graphs: [{ kind: "mapping", id: data.mapping_id, name }],
      pane_states: normalisePaneStates(data?.pane_states, 1),
      situation: normaliseNetworkSituation(data?.situation),
      situation_dismissed: data?.situation_dismissed === true,
    };
  }

  return {
    workspace_id,
    graphs: [{ kind: "ontology" }],
    pane_states: normalisePaneStates(data?.pane_states, 1),
    situation: normaliseNetworkSituation(data?.situation),
    situation_dismissed: data?.situation_dismissed === true,
  };
}

/** Turn a pane's ``getState()`` output into a command the pane's
 *  ``applyCommand`` understands. ``getState`` carries read-only fields
 *  (``loading``, ``node_count``, ``search_results``, etc.) that are
 *  dropped. Ontology graph filters intentionally do not replay on
 *  workspace boot: the default network view must open on the complete
 *  projected graph, not a stale saved filter/window. */
export function paneStateToCommand(
  state: Record<string, unknown> | null,
): Record<string, unknown> | null {
  if (!state) return null;
  const cmd: Record<string, unknown> = {};

  if (state.mapping_filters && typeof state.mapping_filters === "object") {
    cmd.mapping_filters = state.mapping_filters;
  }
  const temporal = parseGeoTemporalSelection(state.geo_temporal);
  if (temporal) {
    cmd.geo_temporal = serialiseGeoTemporalSelection(temporal);
  }

  if (
    typeof state.selected_node_id === "string" &&
    UUID_RE.test(state.selected_node_id)
  ) {
    cmd.select_entity_id = state.selected_node_id;
  } else if (state.selected_node_id === null) {
    // A snapshot that RECORDS a null selection is a deselected pane, and
    // applying it must say so. Silence here left an applying pane holding its
    // old selection, which its own poll then pushed back out -- with two tabs
    // on one workspace the entity the operator just dismissed returned on
    // every sync, forever. Strictly null, not "not a UUID": mapping panes
    // select by an arbitrary user column (numeric ids included), and reading
    // those as deselection would destroy their live selection on every
    // replay. Every pane's getState records the key, null exactly when
    // nothing is selected; a partial state without the key stays silent.
    cmd.clear_selection = true;
  }
  for (const key of [
    "geo_camera",
    "drawn_zones",
    "geo_annotations",
    "geo_timeline_collapsed",
    "geo_map_mode",
    "geo_region_level",
    "geo_region_entity_type",
    "geo_region_counts",
    "geo_show_labels",
    "geo_show_relationships",
    "geo_show_trails",
    "geo_basemap_style",
    "geo_place_labels",
    "geo_overlays",
    "geo_place_label_size",
    "geo_all_time",
    "geo_space_time_search",
  ]) {
    if (state[key] !== undefined) cmd[key] = state[key];
  }

  const nodeSize = restoredNodeSizeCommand(state);
  if (nodeSize !== null) cmd.node_size = nodeSize;
  for (const key of ["color_mode", "shape_mode"]) {
    if (state[key] !== undefined && state[key] !== null) {
      cmd[key] = state[key];
    }
  }

  return Object.keys(cmd).length > 0 ? cmd : null;
}

/** Strip ephemeral / unbounded fields from a pane's full ``getState``
 *  before it lands in the persisted snapshot. ``search_results`` in
 *  particular can contain hundreds of rows — every polled snapshot
 *  would otherwise rewrite those rows into JSONB storage. These
 *  fields are rebuilt live by the pane's hook on rehydrate anyway. */
const SNAPSHOT_STRIPPED_KEYS = new Set([
  "loading",
  "error",
  "node_count",
  "edge_count",
  "total_entities",
  "search_results",
  "highlighted_path",
  "hidden_node_count",
  "path_from_id",
]);

/** Pane-state key holding a geographic pane's drawn region, as a
 *  GeoJSON ``Polygon`` / ``MultiPolygon``. Named here because this
 *  file is the only thing that bounds it before it reaches
 *  ``settings_json``; a geographic pane that publishes its region
 *  under a different key would be persisting an unbounded polygon on
 *  a 500ms poll. */
export function boundGeoAnnotationsForSnapshot(value: unknown) {
  return boundAnnotations(value, boundGeoRegionForSnapshot);
}

export function trimStateForSnapshot(
  state: Record<string, unknown> | null,
): Record<string, unknown> | null {
  if (!state) return null;
  const trimmed: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(state)) {
    if (SNAPSHOT_STRIPPED_KEYS.has(k)) continue;
    // Derived below from the region itself; a stale flag carried in
    // from the pane would outlive the region it described.
    if (k === SNAPSHOT_GEO_REGION_OMITTED_KEY) continue;
    if (k === "geo_temporal") {
      const temporal = parseGeoTemporalSelection(v);
      if (temporal) trimmed[k] = serialiseGeoTemporalSelection(temporal);
      continue;
    }
    if (k === SNAPSHOT_GEO_REGION_KEY) {
      if (v === null || v === undefined) continue;
      const region = boundGeoRegionForSnapshot(v);
      if (region) {
        trimmed[k] = region;
      } else {
        trimmed[SNAPSHOT_GEO_REGION_OMITTED_KEY] = true;
      }
      continue;
    }
    if (k === "drawn_zones") {
      trimmed[k] = boundDrawnZonesForSnapshot(v);
      continue;
    }
    if (k === "geo_annotations") {
      trimmed[k] = boundGeoAnnotationsForSnapshot(v);
      continue;
    }
    if (k === "geo_camera") {
      if (!v || typeof v !== "object" || Array.isArray(v)) continue;
      const raw = v as Record<string, unknown>;
      const keys = [
        "longitude",
        "latitude",
        "zoom",
        "pitch",
        "bearing",
      ] as const;
      const camera: Record<string, number> = {};
      for (const key of keys) {
        const number = raw[key];
        if (typeof number === "number" && Number.isFinite(number))
          camera[key] = number;
      }
      if (Object.keys(camera).length === keys.length) trimmed[k] = camera;
      continue;
    }
    if (k === "geo_space_time_search") {
      const search = parseGeoSpaceTimeSearchRef(v);
      if (search) trimmed[k] = search;
      continue;
    }
    trimmed[k] = v;
  }
  return trimmed;
}

/** Fields that apply to a single pane via ``NetworkPaneHandle``
 *  — distinct from lifecycle (``action``) and workspace-wide
 *  (``reset_all``/``close``/``graphs``) fields. Used by the
 *  dispatcher to decide whether a command has any per-pane intent
 *  at all, so ``set_active_pane`` with no other fields doesn't
 *  trigger an unnecessary dispatch.
 *
 *  MUST stay in sync with the per-pane subset of
 *  ``backend/core/agent/network_workspace_control_tool.py::ControlNetworkWorkspaceTool._PASSTHROUGH_KEYS``
 *  — a key added to the backend schema that is per-pane in intent
 *  but missing here will reach the frontend command blob and be
 *  silently ignored by this dispatcher.
 *
 *  ``view_mode`` is deliberately NOT in this list even though it
 *  targets one pane. It changes the pane DESCRIPTOR in ``graphs[]``,
 *  not the pane's internal state, so it is applied by
 *  ``NetworkSurface.applyViewModeCommand`` off ``surfaceCommandRef``.
 *  Listing it here would additionally route it to the pane handle,
 *  which would queue it against an unmounted pane and report a
 *  target error for a command that already succeeded. */
const PER_PANE_FIELDS = [
  "geo_camera",
  "geo_temporal",
  "geo_timeline_collapsed",
  "geo_map_mode",
  "geo_region_level",
  "geo_region_entity_type",
  "geo_region_counts",
  "geo_show_labels",
  "geo_show_relationships",
  "geo_show_trails",
  "geo_show_imagery",
  "geo_basemap_style",
  "geo_place_labels",
  "geo_overlays",
  "geo_place_label_size",
  "geo_all_time",
  "geo_space_time_search",
  "drawn_zones",
  "geo_annotations",
  "entity_types",
  "relationship_types",
  "min_mention_count",
  "max_nodes",
  "center_entity_id",
  "center_entity_ids",
  "hops",
  "mapping_filters",
  "node_size",
  "size_metric",
  "color_mode",
  "shape_mode",
  "select_entity_id",
  "find_path_from",
  "find_path_to",
  "search_query",
  "hide_node_id",
  "clear_hidden",
  "clear_selection",
  "path_only",
  "highlight_path",
  "highlight_nodes",
  "include_subgraph",
  "clear_path",
  "clear_highlights",
  "recompute_projection",
  "reset",
] as const;

export function hasPerPaneFields(cmd: Record<string, unknown>): boolean {
  return PER_PANE_FIELDS.some((k) => k in cmd);
}

export function serialiseSnapshot(
  snap: NetworkSnapshot,
  opts: { publicationMode: { id: string } | null } = { publicationMode: null },
): Record<string, unknown> {
  const out: Record<string, unknown> = { graphs: snap.graphs };
  if (snap.situation) out.situation = snap.situation;
  if (snap.situation_dismissed) out.situation_dismissed = true;
  if (snap.workspace_id) out.workspace_id = snap.workspace_id;
  if (snap.pane_states.some((s) => s !== null)) {
    out.pane_states = snap.pane_states;
  }
  // Legacy mirror fields let older frontend builds still recognise
  // the single-pane case; purely additive for the current build.
  const single = snap.graphs.length === 1 ? snap.graphs[0] : null;
  if (single) {
    if (single.kind === "ontology") {
      out.source = "entities";
    } else {
      out.source = "mapping";
      out.mapping_id = single.id;
      out.kind = "live";
    }
  }
  // Publication mode (chat seeded from an artifact) is a workspace-
  // wide property — distinct from "one pane happens to be a published
  // snapshot". Only the seed-driven mode pins the workspace to a
  // publication identity in ``workspaceRefFromState``; mid-session
  // pane switches must not flip the workspace identity, otherwise
  // ``ResearchView``'s snapshot-restore overwrites the user's pick
  // with stale snapshots stored under (publication, pub_id).
  if (opts.publicationMode) {
    out.kind = "publication";
    out.publication_id = opts.publicationMode.id;
  }
  return out;
}

export function serialiseWorkspaceSettings(
  snap: NetworkSnapshot,
): Record<string, unknown> {
  return serialiseSnapshot(snap);
}
