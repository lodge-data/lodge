/** Central workspace type metadata shared by picker, panel headers,
 * and workspace links. */

import type { WorkspaceType } from "./useWorkspaceTabs";
import { defineSourceText, defineText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

export interface WorkspaceTypeEntry {
  /** Internal key -- must match a WorkspaceType value. */
  type: NonNullable<WorkspaceType>;
  /** Human-readable label shown in the picker and panel header. */
  label: LocalizedText;
}

const WORKSPACE_REGISTRY: readonly WorkspaceTypeEntry[] = [
  { type: "network", label: defineText("Network Analysis") },
  {
    type: "document_workspace",
    label: defineText("Document Workspace"),
  },
  {
    type: "transform",
    label: defineText("Transform"),
  },
  { type: "spreadsheet", label: defineText("Spreadsheet") },
  { type: "video", label: defineText("Video Workspace") },
  {
    type: "workflow_automation",
    label: defineText("Pipeline"),
  },
  { type: "ontology", label: defineText("Data Map") },
  { type: "app", label: defineText("React App") },
  {
    type: "model_studio",
    label: defineText("Model Workspace"),
  },
];

export function getWorkspaceRegistry(): readonly WorkspaceTypeEntry[] {
  return WORKSPACE_REGISTRY;
}

export function getWorkspaceLabel(type: WorkspaceType): LocalizedText {
  if (!type) return defineSourceText("Workspace");
  return (
    WORKSPACE_REGISTRY.find((e) => e.type === type)?.label ??
    defineSourceText("Workspace")
  );
}

export interface WorkspaceTabLabels {
  /** What the tab shows: the workspace's own name when it has one. */
  label: LocalizedText;
  /** Hover text — always names the kind, since the visible label may not. */
  title: LocalizedText;
}

/** Label + hover text for one workspace tab.
 *
 *  Tabs used to be labelled by kind alone, which made two tabs of the
 *  same kind indistinguishable. The workspace's own name wins when it
 *  has one; the kind moves into the title so a tab still says what it
 *  is.
 *
 *  ``kindLabel`` comes from the workspace manifest, which is keyed by
 *  kind — the static registry above is keyed by *type*, and a
 *  publication's type is ``network`` (it borrows that renderer), so
 *  the type label would call a publication "Network Analysis".
 *  Callers pass the manifest label and fall back to
 *  ``getWorkspaceLabel`` only while the manifest is still loading. */
export function getWorkspaceTabLabels(
  kindLabel: string,
  name: string | null | undefined,
): WorkspaceTabLabels {
  const trimmed = name?.trim();
  if (!trimmed) return { label: kindLabel, title: kindLabel };
  return {
    label: trimmed,
    title: defineSourceText("{value0} ({value1})", {
      value0: trimmed,
      value1: kindLabel,
    }),
  };
}

export { getWorkspaceOpenPath } from "./workspaceOpenPath";
