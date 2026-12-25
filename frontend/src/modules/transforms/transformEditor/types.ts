import type { TransformSummary } from "../api";
import type { LocalizedText } from "@/lib/i18n";

export type PersistAction = "save" | "checkpoint" | "run";
export type TransformEditorTab = "editor" | "tests" | "versions" | "lineage";

export type LoadState =
  | { status: "loading" }
  | { status: "ready"; transform: TransformSummary }
  | { status: "error"; message: LocalizedText };

export interface TransformEditorProps {
  transformId: string;
  projectId: string;
  embedded?: boolean;
}
