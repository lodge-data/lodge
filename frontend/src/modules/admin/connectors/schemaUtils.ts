/**
 * Shared schema helpers for the connector dialogs.
 *
 * Lives in its own file (not the modal/dialog modules) so Vite's
 * fast-refresh stays happy: component modules should export only
 * components, and pulling these helpers out unblocks HMR.
 */

import type { ConnectorSchema } from "@/api/types";

/**
 * `display_name` is a connector-row column edited via the inline rename
 * input on the card / the explicit field in the create dialog. Several
 * source specs still expose it inside `config_schema` as well, which
 * would cause the schema-driven form to render a redundant "Display
 * name" input that writes to `config_json` instead of the row column.
 *
 * Strip it from any schema rendered by `SchemaForm`. The fix is here
 * (not in each source's spec) because the existing specs are stable
 * public contracts and the duplication is a frontend concern.
 */
export function stripDisplayName(schema: ConnectorSchema): ConnectorSchema {
  if (!schema.properties || !("display_name" in schema.properties)) {
    return schema;
  }
  const rest = { ...schema.properties };
  delete rest.display_name;
  return {
    ...schema,
    properties: rest,
    required: schema.required?.filter((k) => k !== "display_name"),
  };
}

export { extractErrorMessage } from "@/api/response";
