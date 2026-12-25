import type { AssetKind } from "@/modules/workspace/api";
import { defineText, type LocalizedText } from "@/lib/i18n";

interface SearchAssetKindMeta {
  displayName: LocalizedText;
  badgeClass: string;
  dotClass: string;
  detailPath: (projectId: string, assetId: string) => string;
}

const SEARCH_ASSET_KIND_META: Record<AssetKind, SearchAssetKindMeta> = {
  entity: {
    displayName: defineText("Entity"),
    badgeClass: "bg-purple-500/10 text-purple-400 border-purple-500/20",
    dotClass: "bg-purple-400",
    detailPath: (p, a) => `/projects/${p}/entities/${a}`,
  },
  ontology_operation: {
    displayName: defineText("Operation"),
    badgeClass: "bg-amber-500/10 text-amber-500 border-amber-500/20",
    dotClass: "bg-amber-500",
    detailPath: (p) => `/projects/${p}/approvals`,
  },
  tabular_ontology_mapping: {
    displayName: defineText("Ontology Mapping"),
    badgeClass: "bg-fuchsia-500/10 text-fuchsia-400 border-fuchsia-500/20",
    dotClass: "bg-fuchsia-400",
    // No standalone detail page; mappings are managed inside automation
    // workspaces, so land on the project's asset gallery.
    detailPath: (p) => `/projects/${p}/workspace`,
  },
  connector: {
    displayName: defineText("Connector"),
    badgeClass: "bg-slate-500/10 text-slate-400 border-slate-500/20",
    dotClass: "bg-slate-400",
    // Connectors are configured inside automation workspaces; the
    // project's asset gallery is the stable home for the asset itself.
    detailPath: (p) => `/projects/${p}/workspace`,
  },
  datatable: {
    displayName: defineText("Table"),
    badgeClass: "bg-sky-500/10 text-sky-400 border-sky-500/20",
    dotClass: "bg-sky-400",
    detailPath: (p, a) => `/projects/${p}/tables/${a}`,
  },
  document: {
    displayName: defineText("Document"),
    badgeClass: "bg-emerald-500/10 text-emerald-400 border-emerald-500/20",
    dotClass: "bg-emerald-400",
    detailPath: (p, a) => `/projects/${p}/documents/${a}`,
  },
  file: {
    displayName: defineText("File"),
    badgeClass: "bg-slate-500/10 text-slate-300 border-slate-500/20",
    dotClass: "bg-slate-300",
    detailPath: (p, a) => `/projects/${p}/files/${a}`,
  },
  video: {
    displayName: defineText("Video"),
    badgeClass: "bg-violet-500/10 text-violet-400 border-violet-500/20",
    dotClass: "bg-violet-400",
    detailPath: (p, a) => `/projects/${p}/videos/${a}`,
  },
  video_workspace: {
    displayName: defineText("Video Workspace"),
    badgeClass: "bg-indigo-500/10 text-indigo-400 border-indigo-500/20",
    dotClass: "bg-indigo-400",
    detailPath: (p, a) => `/projects/${p}/video-workspaces/${a}`,
  },
  document_workspace: {
    displayName: defineText("Document Workspace"),
    badgeClass: "bg-cyan-500/10 text-cyan-400 border-cyan-500/20",
    dotClass: "bg-cyan-400",
    detailPath: (p, a) => `/projects/${p}/document-workspaces/${a}`,
  },
  network_mapping: {
    displayName: defineText("Network Mapping"),
    badgeClass: "bg-indigo-500/10 text-indigo-400 border-indigo-500/20",
    dotClass: "bg-indigo-400",
    detailPath: (p, a) => `/projects/${p}/network?source=mapping&id=${a}`,
  },
  network_workspace: {
    displayName: defineText("Network Workspace"),
    badgeClass: "bg-blue-500/10 text-blue-400 border-blue-500/20",
    dotClass: "bg-blue-400",
    detailPath: (p, a) => `/projects/${p}/network/workspaces/${a}`,
  },
  published_dataset: {
    displayName: defineText("Publication"),
    badgeClass: "bg-rose-500/10 text-rose-400 border-rose-500/20",
    dotClass: "bg-rose-400",
    detailPath: (p, a) => `/projects/${p}/publications/${a}`,
  },
  transform: {
    displayName: defineText("Transform"),
    badgeClass: "bg-yellow-500/10 text-yellow-400 border-yellow-500/20",
    dotClass: "bg-yellow-400",
    detailPath: (p, a) => `/projects/${p}/transforms/${a}`,
  },
  workflow_automation: {
    displayName: defineText("Pipeline"),
    badgeClass: "bg-teal-500/10 text-teal-400 border-teal-500/20",
    dotClass: "bg-teal-400",
    detailPath: (p, a) => `/projects/${p}/automations/${a}`,
  },
  spreadsheet_workspace: {
    displayName: defineText("Spreadsheet"),
    badgeClass: "bg-green-500/10 text-green-400 border-green-500/20",
    dotClass: "bg-green-400",
    detailPath: (p, a) => `/projects/${p}/spreadsheet/${a}`,
  },
  ontology_workspace: {
    displayName: defineText("Data Map"),
    badgeClass: "bg-violet-500/10 text-violet-400 border-violet-500/20",
    dotClass: "bg-violet-400",
    detailPath: (p, a) => `/projects/${p}/ontology-studio/${a}`,
  },
  ontology_studio: {
    displayName: defineText("Data Map"),
    badgeClass: "bg-violet-500/10 text-violet-400 border-violet-500/20",
    dotClass: "bg-violet-400",
    detailPath: (p, a) => `/projects/${p}/ontology-studio/${a}`,
  },
  app_workspace: {
    displayName: defineText("React App"),
    badgeClass: "bg-cyan-500/10 text-cyan-500 border-cyan-500/20",
    dotClass: "bg-cyan-500",
    detailPath: (p, a) => `/projects/${p}/apps/${a}`,
  },
  model: {
    displayName: defineText("AI model"),
    badgeClass: "bg-indigo-500/10 text-indigo-400 border-indigo-500/20",
    dotClass: "bg-indigo-400",
    detailPath: (p, a) => `/projects/${p}/models/${a}`,
  },
};

const UNKNOWN_SEARCH_ASSET_KIND_META: SearchAssetKindMeta = {
  displayName: defineText("Unknown"),
  badgeClass: "bg-muted/50 text-muted-foreground border-border",
  dotClass: "bg-muted-foreground",
  detailPath: (p, a) => `/projects/${p}/assets/${a}`,
};

const CONVERSATION_SEARCH_ASSET_KIND_META: SearchAssetKindMeta = {
  displayName: defineText("Conversation"),
  badgeClass: "bg-fuchsia-500/10 text-fuchsia-400 border-fuchsia-500/20",
  dotClass: "bg-fuchsia-400",
  detailPath: (p, a) => `/projects/${p}/research?conversation=${a}`,
};

export function getSearchAssetKindMeta(kind: string): SearchAssetKindMeta {
  if (kind === "conversation" || kind === "chat") {
    return CONVERSATION_SEARCH_ASSET_KIND_META;
  }
  return (
    (SEARCH_ASSET_KIND_META as Record<string, SearchAssetKindMeta>)[kind] ??
    UNKNOWN_SEARCH_ASSET_KIND_META
  );
}
