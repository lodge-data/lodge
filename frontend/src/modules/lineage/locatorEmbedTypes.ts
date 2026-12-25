import type { GraphEdge, GraphNode } from "@/modules/network-analysis/types";
import type { SpreadsheetPresenceSelection } from "@/modules/spreadsheet/useSpreadsheetPresence";
import type { LocalizedText } from "@/lib/i18n";

export interface LocatorEmbedState {
  status: "idle" | "loading" | "ready" | "error";
  title?: LocalizedText;
  subtitle?: LocalizedText;
  grid?: {
    columns: string[];
    rows: { key: string; values: string[]; highlighted?: boolean }[];
    highlightLabel?: string;
  };
  spreadsheet?: {
    workspaceId: string;
    stateJson: Record<string, unknown>;
    selection: SpreadsheetPresenceSelection | null;
  };
  network?: {
    nodes: GraphNode[];
    edges: GraphEdge[];
    selectedNodeId: string | null;
  };
  rows?: { key: string; label: string; value: string }[];
  text?: string;
  message?: LocalizedText;
}
