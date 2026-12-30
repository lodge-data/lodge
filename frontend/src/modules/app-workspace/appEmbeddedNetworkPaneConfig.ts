import type { NetworkSourceSelection } from "@/modules/network-analysis/DatasetSwitcher";
import {
  DEFAULT_NETWORK_PANE_VISIBILITY,
  type NetworkPaneVisibility,
} from "@/modules/network-analysis/networkPaneVisibility";
import { withViewMode } from "@/modules/network-analysis/networkViewMode";
import type {
  NetworkCommandResult,
  NetworkPaneHandle,
} from "@/modules/network-analysis/paneHandle";
import { UUID_RE } from "@/modules/network-analysis/graphsUrl";
import {
  parseNodeSummaryCardOptions,
  type NodeSummaryCardOptions,
} from "@/modules/network-analysis/nodeSummaryCard";
import { isNodeSize } from "@/modules/network-analysis/nodeSize";
import { defineSourceText } from "@/lib/i18n";
import { APP_THEME_TOKEN_NAMES, type AppThemeSnapshot, MAX_THEME_VALUE_CHARS } from "./appTheme";

interface EmbeddedNetworkOptions {
  controls?: boolean | ({ all?: boolean } & Partial<NetworkPaneVisibility>);
  lockView?: boolean;
  card?: unknown;
  theme?: unknown;
  nodeSize?: unknown;
}

export interface ParsedEmbeddedNetwork {
  source: NetworkSourceSelection;
  initialState: Record<string, unknown> | null;
  visibility: NetworkPaneVisibility;
  lockView: boolean;
  card: NodeSummaryCardOptions | null;
}

const VISIBILITY_KEYS = Object.keys(
  DEFAULT_NETWORK_PANE_VISIBILITY,
) as (keyof NetworkPaneVisibility)[];

/**
 * The embed's theme override, from ``embed_options.theme``.
 *
 * The embed inherits the operator's Lodge theme by default, which paints a
 * dark pane inside a light-styled app (the "black frame"). An app that
 * commits to one look declares it here; when the override differs from the
 * captured snapshot the caller must DROP the snapshot's inlined tokens and
 * let the renderer frame's own stylesheet supply the palette — the captured
 * tokens are the other mode's values.
 */
export function embeddedNetworkThemeOverride(
  initialData: Record<string, unknown>,
): "light" | "dark" | null {
  const options = record(initialData.embed_options);
  const theme = options?.theme;
  return theme === "light" || theme === "dark" ? theme : null;
}

/**
 * The theme a pane renders with: the host's, unless the embed pins the other
 * mode, in which case the host's inlined tokens (the other mode's values) are
 * dropped and the frame's own stylesheet supplies the pinned mode's palette.
 */
export function embeddedNetworkTheme(
  host: AppThemeSnapshot,
  initialData: Record<string, unknown>,
): AppThemeSnapshot {
  const override = embeddedNetworkThemeOverride(initialData);
  return override && override !== host.mode
    ? { mode: override, tone: host.tone, tokens: {} }
    : host;
}

/** A theme received over the frame's port, or null when it is malformed. */
export function readFrameTheme(value: unknown): AppThemeSnapshot | null {
  const theme = record(value);
  const tokens = record(theme?.tokens);
  if (!theme || !tokens) return null;
  if (theme.mode !== "light" && theme.mode !== "dark") return null;
  const clean: AppThemeSnapshot["tokens"] = {};
  for (const name of APP_THEME_TOKEN_NAMES) {
    const token = tokens[name];
    if (typeof token === "string" && token.length > 0 && token.length <= MAX_THEME_VALUE_CHARS) {
      clean[name] = token;
    }
  }
  return {
    mode: theme.mode,
    tone: theme.tone === "warm" ? "warm" : "neutral",
    tokens: clean,
  };
}

export function parseEmbeddedNetwork(
  initialData: Record<string, unknown>,
): ParsedEmbeddedNetwork {
  const paneState = Array.isArray(initialData.pane_states)
    ? initialData.pane_states[0]
    : null;
  const source = parseSource(initialData.graphs, paneState);
  const initialState = parseInitialState(initialData.graphs, paneState);
  const rawOptions = initialData.embed_options;
  const options =
    rawOptions && typeof rawOptions === "object" && !Array.isArray(rawOptions)
      ? (rawOptions as EmbeddedNetworkOptions)
      : {};
  const rawControls = options.controls;
  const baseVisible =
    rawControls &&
    typeof rawControls === "object" &&
    rawControls.all !== undefined
      ? rawControls.all === true
      : rawControls !== false;
  const explicitControl = (
    key: keyof NetworkPaneVisibility,
  ): boolean | undefined => {
    const value =
      rawControls && typeof rawControls === "object"
        ? rawControls[key]
        : undefined;
    return typeof value === "boolean" ? value : undefined;
  };
  const visibility = Object.fromEntries(
    VISIBILITY_KEYS.map((key) => [key, explicitControl(key) ?? baseVisible]),
  ) as unknown as NetworkPaneVisibility;
  // The size toggle is a styling control: an app that hid styling before the
  // toggle existed must not grow a new button, so it follows styling unless
  // the app names it.
  visibility.nodeSize = explicitControl("nodeSize") ?? visibility.styling;
  // An app's reader is looking at places or people, not at a graph being
  // operated: the footer and the replay clock appear when they have something
  // to say, unless the app asks for them by name.
  if (baseVisible) {
    visibility.status = explicitControl("status") ?? "problems";
    visibility.timeline = explicitControl("timeline") ?? "recorded";
  }
  const lockView = options.lockView === true;
  if (lockView) visibility.viewSwitcher = false;
  const card = parseNodeSummaryCardOptions(options.card);
  return {
    source,
    initialState: withEmbedNodeSize(initialState, options.nodeSize),
    visibility,
    lockView,
    card,
  };
}

/**
 * The app's ``nodeSize`` prop, folded into the pane's restored state.
 *
 * The prop wins over a ``node_size`` / ``size_metric`` in ``initialView``:
 * it is the documented, typed surface, and two answers to one question must
 * resolve the same way every time. Unset leaves the pane at its uniform
 * default. The SDK component rejects unknown values before they get here;
 * one that arrives anyway (a hand-rolled RPC) is dropped rather than drawn.
 */
function withEmbedNodeSize(
  initialState: Record<string, unknown> | null,
  nodeSize: unknown,
): Record<string, unknown> | null {
  if (!isNodeSize(nodeSize)) return initialState;
  return { ...(initialState ?? {}), node_size: nodeSize };
}

const SOURCE_DESCRIPTOR_KEYS = new Set([
  "source",
  "kind",
  "view",
  "view_mode",
  "id",
  "name",
  "source_kind",
]);

function record(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function paneSettings(value: unknown): Record<string, unknown> {
  const raw = record(value);
  if (!raw) return {};
  return Object.fromEntries(
    Object.entries(raw).filter(
      ([key, setting]) =>
        !SOURCE_DESCRIPTOR_KEYS.has(key) && setting !== undefined,
    ),
  );
}

function parseInitialState(
  rawGraphs: unknown,
  rawPaneState: unknown,
): Record<string, unknown> | null {
  const graph = record(Array.isArray(rawGraphs) ? rawGraphs[0] : null);
  const state = {
    ...paneSettings(graph?.source),
    ...paneSettings(graph),
    ...paneSettings(rawPaneState),
  };
  return Object.keys(state).length > 0 ? state : null;
}

function networkView(...values: unknown[]): "geographic" | "spatial" | null {
  const view = values.find(
    (value) => value === "geographic" || value === "spatial",
  );
  return view === "geographic" || view === "spatial" ? view : null;
}

function parseSource(
  rawGraphs: unknown,
  rawPaneState: unknown,
): NetworkSourceSelection {
  const raw = Array.isArray(rawGraphs) ? rawGraphs[0] : null;
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    return { kind: "ontology" };
  }
  const graph = raw as Record<string, unknown>;
  const nested = graph.source;
  const source =
    nested && typeof nested === "object" && !Array.isArray(nested)
      ? (nested as Record<string, unknown>)
      : graph;
  const paneState =
    rawPaneState &&
    typeof rawPaneState === "object" &&
    !Array.isArray(rawPaneState)
      ? (rawPaneState as Record<string, unknown>)
      : {};
  if (source.kind === "geographic" || source.kind === "spatial") {
    return { kind: "ontology", view: source.kind };
  }
  if (source.kind === "ontology") {
    const view = networkView(
      source.view,
      source.view_mode,
      graph.view,
      graph.view_mode,
      paneState.view_mode,
    );
    return view ? { kind: "ontology", view } : { kind: "ontology" };
  }
  if (
    (source.kind === "mapping" || source.kind === "publication") &&
    typeof source.id === "string" &&
    UUID_RE.test(source.id)
  ) {
    const name =
      typeof source.name === "string" ? source.name.slice(0, 512) : "";
    if (source.kind === "mapping") {
      return { kind: "mapping", id: source.id, name };
    }
    const sourceKind =
      source.source_kind === "mapping" || source.source_kind === "entities"
        ? source.source_kind
        : undefined;
    return {
      kind: "publication",
      id: source.id,
      name,
      ...(sourceKind ? { source_kind: sourceKind } : {}),
    };
  }
  return { kind: "ontology" };
}

export async function applyEmbeddedNetworkCommand({
  rawCommand,
  currentSource,
  changeSource,
  setFiltersOpen,
  handle,
  visibility,
  lockView,
}: {
  rawCommand: Record<string, unknown>;
  currentSource: NetworkSourceSelection;
  changeSource: (source: NetworkSourceSelection) => void;
  setFiltersOpen: (open: boolean) => void;
  handle: NetworkPaneHandle;
  visibility: NetworkPaneVisibility;
  lockView: boolean;
}): Promise<void | NetworkCommandResult> {
  const command = { ...rawCommand };
  const requestedView = command.view_mode;
  delete command.view_mode;

  if (requestedView !== undefined) {
    if (
      requestedView !== "relational" &&
      requestedView !== "geographic" &&
      requestedView !== "spatial"
    ) {
      return {
        ok: false,
        message: defineSourceText(
          "view_mode must be relational, geographic, or spatial.",
        ),
      };
    }
    if (currentSource.kind !== "ontology") {
      return {
        ok: false,
        message: defineSourceText(
          "Only ontology networks support spatial views.",
        ),
      };
    }
    const currentView = currentSource.view ?? "relational";
    if (lockView && requestedView !== currentView) {
      return {
        ok: false,
        message: defineSourceText("This embedded network view is locked."),
      };
    }
    if (!lockView && requestedView !== currentView) {
      changeSource(withViewMode(currentSource, requestedView));
    }
  }

  if (typeof command.show_filters_panel === "boolean") {
    if (!visibility.filters && command.show_filters_panel) {
      return {
        ok: false,
        message: defineSourceText(
          "Filter controls are hidden for this embedded network.",
        ),
      };
    }
    if (visibility.filters) setFiltersOpen(command.show_filters_panel);
    delete command.show_filters_panel;
  }
  delete command.pane_index;

  if (Object.keys(command).length === 0) return { ok: true };
  return await handle.applyCommand(command);
}
