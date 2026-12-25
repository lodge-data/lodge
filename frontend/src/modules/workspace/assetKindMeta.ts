import { IconBox } from "@tabler/icons-react";
import type { ComponentType } from "react";
import type { ShellIconProps } from "@/components/layout/ShellIcons";
import type { HubKind } from "@/modules/workspace-hub/api";
import type { AssetKind } from "./api";
import { buildLocatorSuffix } from "./assetKindLocatorBuild";
import type { AssetLocatorPayload } from "./assetLocators";
import { ASSET_KIND_LOGOS, ConversationLogo } from "./runtimeLogos";
import { defineText, type LocalizedText } from "@/lib/i18n";

type AssetKindIcon = ComponentType<ShellIconProps>;

/** Frontend-side metadata per asset kind.
 *
 * The backend registry carries the same display name + icon identifier,
 * but the concrete icon component, detail-page URL pattern, and chat-
 * seed mapping are view concerns we keep here. Adding a new kind is an
 * entry in this map plus an enum extension in ``modules/workspace/api.ts``.
 */
export interface AssetKindFrontendMeta {
  Icon: AssetKindIcon;
  displayName: LocalizedText;
  /** Pill-style badge classes (bg + text + border tinted to the kind).
   * Used by the filter-bar kind chips. The two-line ``AssetRow``
   * uses ``accentTextClass`` + ``accentBgClass`` separately for
   * finer-grained styling. */
  badgeClass: string;
  /** Tailwind text-color class isolated from ``badgeClass`` so the
   * row can render a small dot + label without the full pill chrome. */
  accentTextClass: string;
  /** Tailwind bg-color class (tinted) for the thumbnail surface. */
  accentBgClass: string;
  /** Builds a module-detail route for (projectId, assetId). When
   * ``locator`` is supplied, a kind-specific URL extension (hash or
   * query) is appended so a destination page can deep-link to a
   * specific position inside the asset — paragraph, cell, row, etc.
   * The per-kind URL grammar lives in ``assetKindLocator``; kinds
   * without an entry there ignore the locator and return the base
   * path unchanged. */
  detailPath: (
    projectId: string,
    assetId: string,
    locator?: AssetLocatorPayload,
  ) => string;
  /** Optional override for citation pick-mode navigation. When the
   * citer's "Add location" button routes the user into the cited
   * asset, it prefers ``pickPath`` over ``detailPath`` when defined.
   *
   * The distinction matters for kinds whose ``detailPath`` points at
   * a hub/info page (lists of related citations, lineage, etc.) —
   * the hub can't render the actual content the user needs to click
   * to produce a locator. For spreadsheets the hub shows linked
   * chats; the standalone workspace (Univer surface) is where you
   * see and click cells.
   *
   * If unset, pick-mode navigation falls back to ``detailPath``. */
  pickPath?: (projectId: string, assetId: string) => string;
  /** Optional override for citation "Open" navigation. ``detailPath``
   * is hub/info-first for many workspaces, but a citation locator
   * should open the actual content surface and focus the selected
   * paragraph/cell/node/feature. */
  locationPath?: (
    projectId: string,
    assetId: string,
    locator?: AssetLocatorPayload,
  ) => string;
  /** Workspace kind opened in the research surface's workspace tabs.
   * Null kinds keep their normal asset routes. */
  chatKind: HubKind | null;
  /** Whether a user can author manual citations *from* this kind.
   * When ``true``, the shared ``CitationButton`` appears on this
   * kind's detail page. Default ``true`` for every existing kind —
   * opt-outs must be explicit. The cross-stack drift gate
   * ``test_citation_button_surface_parity.py`` enforces that every
   * backend ``AssetKind`` declares a citable posture on the
   * frontend; adding a new kind without ``citable`` fails CI. */
  citable: boolean;
  /** Pick-mode posture: describes whether this kind supports being
   * navigated *to* in citation pick mode — i.e. whether its detail
   * page renders the affordances that let a user click a specific
   * paragraph / cell / segment / row / etc. and complete a citation
   * with a structured ``cited_locator``.
   *
   * - ``"registered"`` — the detail page handles pick mode today.
   * - ``"deferred"`` — the kind has ``LOCATOR_HANDLERS`` registered
   *   (deep-link grammar) but the destination-side pick affordance
   *   hasn't shipped yet. The cite-button dialog still offers
   *   "Add location" but the destination page falls back to the
   *   no-locator path.
   * - ``"none"`` — picking a structured location doesn't apply to
   *   this kind (e.g. transform, entity). The cite button still
   *   works; it just records the citation without a locator.
   *
   * Drift gate ``test_locator_picker_parity.py`` asserts every kind
   * with a ``LOCATOR_HANDLERS`` entry has either ``"registered"`` or
   * ``"deferred"`` here — adding a new locator grammar without
   * thinking through pick mode fails CI. */
  pickMode: "registered" | "deferred" | "none";
}

export const ASSET_KIND_META: Record<AssetKind, AssetKindFrontendMeta> = {
  entity: {
    Icon: ASSET_KIND_LOGOS.entity,
    displayName: defineText("Entity"),
    badgeClass: "bg-purple-500/10 text-purple-400 border-purple-500/20",
    accentTextClass: "text-purple-400",
    accentBgClass: "bg-purple-500/10",
    detailPath: (p, a) => `/projects/${p}/entities/${a}`,
    chatKind: null,
    citable: true,
    pickMode: "none",
  },
  ontology_operation: {
    Icon: ASSET_KIND_LOGOS.ontology_operation,
    displayName: defineText("Operation"),
    badgeClass: "bg-amber-500/10 text-amber-500 border-amber-500/20",
    accentTextClass: "text-amber-500",
    accentBgClass: "bg-amber-500/10",
    detailPath: (p) => `/projects/${p}/approvals`,
    chatKind: null,
    citable: false,
    pickMode: "none",
  },
  tabular_ontology_mapping: {
    Icon: ASSET_KIND_LOGOS.tabular_ontology_mapping,
    displayName: defineText("Ontology Mapping"),
    badgeClass: "bg-fuchsia-500/10 text-fuchsia-400 border-fuchsia-500/20",
    accentTextClass: "text-fuchsia-400",
    accentBgClass: "bg-fuchsia-500/10",
    // Mappings have no standalone detail page; they are produced and
    // managed inside automation workspaces, so land on the project's
    // asset gallery where the owning automation is discoverable.
    detailPath: (p) => `/projects/${p}/workspace`,
    chatKind: null,
    citable: false,
    pickMode: "none",
  },
  connector: {
    Icon: ASSET_KIND_LOGOS.connector,
    displayName: defineText("Connector"),
    badgeClass: "bg-slate-500/10 text-slate-400 border-slate-500/20",
    accentTextClass: "text-slate-400",
    accentBgClass: "bg-slate-500/10",
    // Connectors are configured inside automation workspaces
    // (``/projects/{p}/automations/{definitionId}``); without a
    // definition id the project's asset gallery is the stable home.
    detailPath: (p) => `/projects/${p}/workspace`,
    chatKind: null,
    citable: false,
    pickMode: "none",
  },
  datatable: {
    Icon: ASSET_KIND_LOGOS.datatable,
    displayName: defineText("Table"),
    badgeClass: "bg-sky-500/10 text-sky-400 border-sky-500/20",
    accentTextClass: "text-sky-400",
    accentBgClass: "bg-sky-500/10",
    detailPath: (p, a, locator) =>
      `/projects/${p}/tables/${a}${buildLocatorSuffix("datatable", locator)}`,
    // Datatables have no inherent editable surface -- pick mode
    // routes through a redirector that opens (or creates) a
    // spreadsheet workspace bound to this table, then forwards
    // pick params so the spreadsheet's row-click handler completes
    // the pick against the datatable. See ``DataTablePickRedirect``.
    pickPath: (p, a) => `/projects/${p}/tables/${a}/pick`,
    locationPath: (p, a, locator) =>
      `/projects/${p}/tables/${a}/open${buildLocatorSuffix("datatable", locator)}`,
    chatKind: null,
    citable: true,
    pickMode: "registered",
  },
  document: {
    Icon: ASSET_KIND_LOGOS.document,
    displayName: defineText("Document"),
    badgeClass: "bg-emerald-500/10 text-emerald-400 border-emerald-500/20",
    accentTextClass: "text-emerald-400",
    accentBgClass: "bg-emerald-500/10",
    detailPath: (p, a, locator) =>
      `/projects/${p}/documents/${a}${buildLocatorSuffix("document", locator)}`,
    // Documents are the one locator-bearing kind whose detail page
    // *is* the picking surface -- DocumentBodyCard renders the body
    // chunks as clickable paragraphs. pickPath == detailPath.
    pickPath: (p, a) => `/projects/${p}/documents/${a}`,
    locationPath: (p, a, locator) =>
      `/projects/${p}/documents/${a}/open${buildLocatorSuffix("document", locator)}`,
    chatKind: null,
    citable: true,
    pickMode: "registered",
  },
  file: {
    Icon: ASSET_KIND_LOGOS.file,
    displayName: defineText("File"),
    badgeClass: "bg-slate-500/10 text-slate-300 border-slate-500/20",
    accentTextClass: "text-slate-300",
    accentBgClass: "bg-slate-500/10",
    detailPath: (p, a) => `/projects/${p}/files/${a}`,
    // The file info page is the picking surface once the deferred
    // picker lands (pickMode "deferred": locator grammar registered,
    // in-page picker pending). Same shape as ``document``.
    pickPath: (p, a) => `/projects/${p}/files/${a}`,
    locationPath: (p, a, locator) =>
      `/projects/${p}/files/${a}${buildLocatorSuffix("file", locator)}`,
    chatKind: null,
    citable: true,
    pickMode: "deferred",
  },
  video: {
    Icon: ASSET_KIND_LOGOS.video,
    displayName: defineText("Video"),
    badgeClass: "bg-violet-500/10 text-violet-400 border-violet-500/20",
    accentTextClass: "text-violet-400",
    accentBgClass: "bg-violet-500/10",
    detailPath: (p, a, locator) =>
      `/projects/${p}/videos/${a}${buildLocatorSuffix("video", locator)}`,
    pickPath: (p, a) => `/projects/${p}/videos/${a}/open`,
    locationPath: (p, a, locator) =>
      `/projects/${p}/videos/${a}/open${buildLocatorSuffix("video", locator)}`,
    chatKind: null,
    citable: true,
    pickMode: "deferred",
  },
  video_workspace: {
    Icon: ASSET_KIND_LOGOS.video_workspace,
    displayName: defineText("Video Workspace"),
    // Indigo, not the Video asset's violet: the two kinds sit next
    // to each other in the gallery and search, so the badge has to
    // separate them the same way the mark does.
    badgeClass: "bg-indigo-500/10 text-indigo-400 border-indigo-500/20",
    accentTextClass: "text-indigo-400",
    accentBgClass: "bg-indigo-500/10",
    detailPath: (p, a) => `/projects/${p}/video-workspaces/${a}`,
    pickPath: (p, a) => `/projects/${p}/workspaces/video/${a}/standalone`,
    locationPath: (p, a, locator) =>
      `/projects/${p}/workspaces/video/${a}/standalone${buildLocatorSuffix("video_workspace", locator)}`,
    chatKind: "video",
    citable: true,
    pickMode: "deferred",
  },
  document_workspace: {
    Icon: ASSET_KIND_LOGOS.document_workspace,
    displayName: defineText("Document Workspace"),
    badgeClass: "bg-cyan-500/10 text-cyan-400 border-cyan-500/20",
    accentTextClass: "text-cyan-400",
    accentBgClass: "bg-cyan-500/10",
    detailPath: (p, a) => `/projects/${p}/document-workspaces/${a}`,
    pickPath: (p, a) => `/projects/${p}/document-workspaces/${a}/edit`,
    locationPath: (p, a, locator) =>
      `/projects/${p}/document-workspaces/${a}/edit${buildLocatorSuffix(
        "document_workspace",
        locator,
      )}`,
    chatKind: "document_workspace",
    citable: true,
    pickMode: "registered",
  },
  network_mapping: {
    Icon: ASSET_KIND_LOGOS.network_mapping,
    displayName: defineText("Network Mapping"),
    badgeClass: "bg-indigo-500/10 text-indigo-400 border-indigo-500/20",
    accentTextClass: "text-indigo-400",
    accentBgClass: "bg-indigo-500/10",
    detailPath: (p, a) => `/projects/${p}/network?source=mapping&id=${a}`,
    chatKind: null,
    citable: true,
    pickMode: "none",
  },
  network_workspace: {
    Icon: ASSET_KIND_LOGOS.network_workspace,
    displayName: defineText("Network Workspace"),
    badgeClass: "bg-blue-500/10 text-blue-400 border-blue-500/20",
    accentTextClass: "text-blue-400",
    accentBgClass: "bg-blue-500/10",
    detailPath: (p, a, locator) =>
      `/projects/${p}/network/workspaces/${a}${buildLocatorSuffix("network_workspace", locator)}`,
    // Picker lives in ``CompactOntologyPane`` which mounts inside
    // ``NetworkWorkspace`` (the standalone surface), not on the hub.
    pickPath: (p, a) => `/projects/${p}/workspaces/network/${a}/standalone`,
    locationPath: (p, a, locator) =>
      `/projects/${p}/workspaces/network/${a}/standalone${buildLocatorSuffix("network_workspace", locator)}`,
    chatKind: "network",
    citable: true,
    pickMode: "registered",
  },
  published_dataset: {
    Icon: ASSET_KIND_LOGOS.published_dataset,
    displayName: defineText("Publication"),
    badgeClass: "bg-rose-500/10 text-rose-400 border-rose-500/20",
    accentTextClass: "text-rose-400",
    accentBgClass: "bg-rose-500/10",
    detailPath: (p, a) => `/projects/${p}/publications/${a}`,
    chatKind: "publication",
    citable: true,
    pickMode: "none",
  },
  transform: {
    Icon: ASSET_KIND_LOGOS.transform,
    displayName: defineText("Transform"),
    badgeClass: "bg-yellow-500/10 text-yellow-400 border-yellow-500/20",
    accentTextClass: "text-yellow-400",
    accentBgClass: "bg-yellow-500/10",
    detailPath: (p, a) => `/projects/${p}/transforms/${a}`,
    chatKind: "transform",
    citable: true,
    pickMode: "none",
  },
  workflow_automation: {
    Icon: ASSET_KIND_LOGOS.workflow_automation,
    displayName: defineText("Pipeline"),
    badgeClass: "bg-teal-500/10 text-teal-400 border-teal-500/20",
    accentTextClass: "text-teal-400",
    accentBgClass: "bg-teal-500/10",
    detailPath: (p, a) => `/projects/${p}/automations/${a}`,
    chatKind: "workflow_automation",
    citable: true,
    pickMode: "none",
  },
  spreadsheet_workspace: {
    Icon: ASSET_KIND_LOGOS.spreadsheet_workspace,
    displayName: defineText("Spreadsheet"),
    badgeClass: "bg-green-500/10 text-green-400 border-green-500/20",
    accentTextClass: "text-green-400",
    accentBgClass: "bg-green-500/10",
    detailPath: (p, a, locator) =>
      `/projects/${p}/spreadsheet/${a}${buildLocatorSuffix("spreadsheet_workspace", locator)}`,
    pickPath: (p, a) => `/projects/${p}/workspaces/spreadsheet/${a}/standalone`,
    locationPath: (p, a, locator) =>
      `/projects/${p}/workspaces/spreadsheet/${a}/standalone${buildLocatorSuffix("spreadsheet_workspace", locator)}`,
    chatKind: "spreadsheet",
    citable: true,
    pickMode: "registered",
  },
  ontology_workspace: {
    Icon: ASSET_KIND_LOGOS.ontology_workspace,
    displayName: defineText("Data Map"),
    badgeClass: "bg-violet-500/10 text-violet-400 border-violet-500/20",
    accentTextClass: "text-violet-400",
    accentBgClass: "bg-violet-500/10",
    detailPath: (p, a) => `/projects/${p}/ontology-studio/${a}`,
    chatKind: "ontology",
    citable: true,
    pickMode: "none",
  },
  ontology_studio: {
    Icon: ASSET_KIND_LOGOS.ontology_workspace,
    displayName: defineText("Data Map"),
    badgeClass: "bg-violet-500/10 text-violet-400 border-violet-500/20",
    accentTextClass: "text-violet-400",
    accentBgClass: "bg-violet-500/10",
    detailPath: (p, a) => `/projects/${p}/ontology-studio/${a}`,
    chatKind: "ontology",
    citable: true,
    pickMode: "none",
  },
  app_workspace: {
    Icon: ASSET_KIND_LOGOS.app_workspace,
    displayName: defineText("React App"),
    badgeClass: "bg-cyan-500/10 text-cyan-500 border-cyan-500/20",
    accentTextClass: "text-cyan-500",
    accentBgClass: "bg-cyan-500/10",
    detailPath: (p, a) => `/projects/${p}/apps/${a}`,
    locationPath: (p, a) => `/projects/${p}/workspaces/app/${a}/standalone`,
    chatKind: "app",
    citable: true,
    pickMode: "none",
  },
  model: {
    Icon: ASSET_KIND_LOGOS.model,
    displayName: defineText("AI model"),
    badgeClass: "bg-indigo-500/10 text-indigo-400 border-indigo-500/20",
    accentTextClass: "text-indigo-400",
    accentBgClass: "bg-indigo-500/10",
    detailPath: (p, a) => `/projects/${p}/models/${a}`,
    chatKind: null,
    citable: true,
    pickMode: "none",
  },
};

/**
 * Fallback meta used when a kind is missing from ``ASSET_KIND_META``.
 *
 * The backend registry can grow ahead of this map (e.g. when a new
 * asset kind ships server-side before the frontend release that
 * teaches the gallery what it looks like). Without a fallback, every
 * caller of ``ASSET_KIND_META[kind]`` crashes with "Cannot read
 * properties of undefined" on render — which takes the entire
 * artifacts page down for a single missing entry. ``UNKNOWN_KIND_META``
 * keeps the page rendering with a generic icon + neutral badge so
 * shipping a new server-side kind never bricks the frontend.
 */
const UNKNOWN_KIND_META: AssetKindFrontendMeta = {
  Icon: IconBox,
  displayName: defineText("Unknown"),
  badgeClass: "bg-muted/50 text-muted-foreground border-border",
  accentTextClass: "text-muted-foreground",
  accentBgClass: "bg-muted/40",
  detailPath: (p, a) => `/projects/${p}/assets/${a}`,
  chatKind: null,
  citable: true,
  pickMode: "none",
};

function buildConversationLocatorSuffix(locator?: AssetLocatorPayload): string {
  if (!locator || typeof locator !== "object") return "";
  const entries = Object.entries(locator as Record<string, unknown>);
  if (entries.length === 0) return "";
  const params = new URLSearchParams();
  params.set("locator", JSON.stringify(locator));
  return `#${params.toString()}`;
}

const CONVERSATION_KIND_META: AssetKindFrontendMeta = {
  Icon: ConversationLogo,
  displayName: defineText("Conversation"),
  badgeClass: "bg-fuchsia-500/10 text-fuchsia-400 border-fuchsia-500/20",
  accentTextClass: "text-fuchsia-400",
  accentBgClass: "bg-fuchsia-500/10",
  detailPath: (p, a, locator) =>
    `/projects/${p}/research?conversation=${a}${buildConversationLocatorSuffix(locator)}`,
  locationPath: (p, a, locator) =>
    `/projects/${p}/research?conversation=${a}${buildConversationLocatorSuffix(locator)}`,
  chatKind: null,
  citable: false,
  pickMode: "none",
};

/**
 * Look up frontend meta for an asset kind, falling back to a generic
 * "unknown" entry when the backend registers a kind that this
 * frontend bundle doesn't know about yet. Always returns a usable
 * meta — callers can dereference ``.Icon`` / ``.displayName`` /
 * ``.badgeClass`` without null checks.
 */
export function getAssetKindMeta(kind: string): AssetKindFrontendMeta {
  if (kind === "conversation" || kind === "chat") {
    return CONVERSATION_KIND_META;
  }
  return (
    (ASSET_KIND_META as Record<string, AssetKindFrontendMeta>)[kind] ??
    UNKNOWN_KIND_META
  );
}
