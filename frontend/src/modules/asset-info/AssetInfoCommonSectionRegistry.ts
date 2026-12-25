import type { AssetKind } from "@/modules/workspace/api";

export type AssetInfoSectionId =
  | "lineage"
  | "citations"
  | "notes"
  | "customFields"
  | "quality"
  | "terms"
  | "activity";

interface AssetInfoSectionConfig {
  sections: readonly AssetInfoSectionId[];
}

const STANDARD_INFO_SECTIONS = [
  "lineage",
  "citations",
  "notes",
  "customFields",
  "quality",
  "terms",
  "activity",
] as const satisfies readonly AssetInfoSectionId[];

const NO_INFO_SECTIONS = [] as const satisfies readonly AssetInfoSectionId[];

/** Registry-owned asset info sections.
 *
 * Asset pages render asset-specific panels themselves, then hand off
 * to this registry for the common operational surface. That makes a
 * new asset kind fail visibly during implementation if it does not
 * decide which shared sections belong on its info page.
 */
export const ASSET_INFO_SECTION_REGISTRY: Record<
  AssetKind,
  AssetInfoSectionConfig
> = {
  entity: { sections: STANDARD_INFO_SECTIONS },
  ontology_operation: { sections: NO_INFO_SECTIONS },
  tabular_ontology_mapping: { sections: NO_INFO_SECTIONS },
  connector: { sections: NO_INFO_SECTIONS },
  datatable: { sections: STANDARD_INFO_SECTIONS },
  document: { sections: STANDARD_INFO_SECTIONS },
  document_workspace: { sections: STANDARD_INFO_SECTIONS },
  file: { sections: STANDARD_INFO_SECTIONS },
  video: { sections: STANDARD_INFO_SECTIONS },
  video_workspace: { sections: STANDARD_INFO_SECTIONS },
  network_mapping: { sections: NO_INFO_SECTIONS },
  network_workspace: { sections: STANDARD_INFO_SECTIONS },
  published_dataset: { sections: STANDARD_INFO_SECTIONS },
  transform: { sections: STANDARD_INFO_SECTIONS },
  workflow_automation: { sections: STANDARD_INFO_SECTIONS },
  spreadsheet_workspace: { sections: STANDARD_INFO_SECTIONS },
  ontology_workspace: { sections: STANDARD_INFO_SECTIONS },
  ontology_studio: { sections: [] },
  app_workspace: { sections: STANDARD_INFO_SECTIONS },
  model: { sections: STANDARD_INFO_SECTIONS },
};

export function assetInfoCommonSectionIds(
  kind: AssetKind,
): readonly AssetInfoSectionId[] {
  return ASSET_INFO_SECTION_REGISTRY[kind].sections;
}
