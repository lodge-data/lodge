import { defineSourceText } from "@/lib/i18n";
import type { TransformInput } from "./api";

export function formatTransformInputLabel(input: TransformInput) {
  const name = input.name || input.kind;
  if (input.kind === "document" && (input.mode === "query" || input.where)) {
    const where = input.where ?? input.query ?? {};
    const connectorId =
      typeof where.connector_id === "string"
        ? where.connector_id.slice(0, 8)
        : typeof where.connector_config_id === "string"
          ? where.connector_config_id.slice(0, 8)
          : null;
    return connectorId
      ? defineSourceText("{value0} (documents from {value1})", { value0: name, value1: connectorId })
      : defineSourceText("{value0} (documents)", { value0: name });
  }
  if (input.kind === "datatable" && input.id) {
    return defineSourceText("{value0} (table {value1})", { value0: name, value1: input.id.slice(0, 8) });
  }
  return name;
}
