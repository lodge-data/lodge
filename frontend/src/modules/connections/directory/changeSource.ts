import type { ConnectorTypeSpec, SchemaFormValue } from "@/api/types";
import { stripDisplayName } from "@/modules/admin/connectors/schemaUtils";

/** Whether a saved connection of this type has anything to change besides its sign-in. */
export function hasChangeableSettings(spec: ConnectorTypeSpec): boolean {
  const fixed = new Set(spec.fixed_settings ?? []);
  const properties = stripDisplayName(spec.config_schema).properties ?? {};
  return Object.keys(properties).some((key) => !fixed.has(key));
}

/** Types that can take their list from one of the project's tables. */
export function usesDataTables(spec: ConnectorTypeSpec): boolean {
  return "seed_datatable_id" in (spec.config_schema.properties ?? {});
}

/** The saved settings as the form edits them. A key the type no longer has is left out,
 *  because saving it back is refused. An old single Drive folder becomes the first item of
 *  the folder list, so more can be added beside it. */
export function editableConfig(
  spec: ConnectorTypeSpec,
  saved: SchemaFormValue,
  hasLogin: boolean,
): SchemaFormValue {
  const properties = spec.config_schema.properties ?? {};
  const kept: SchemaFormValue = Object.fromEntries(
    Object.entries(saved).filter(
      ([key]) => key in properties || (hasLogin && key === "resource_labels"),
    ),
  );
  if (spec.connector_type !== "google_drive") return kept;
  const folder = kept.folder_id;
  const listed = Array.isArray(kept.folder_ids) ? kept.folder_ids : [];
  if (typeof folder !== "string" || !folder || listed.length > 0) return kept;
  kept.folder_ids = [folder];
  delete kept.folder_id;
  return kept;
}
