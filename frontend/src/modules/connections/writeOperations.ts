import { defineText, type LocalizedText } from "@/lib/i18n";

/** Labels for the write operations connector writers declare. An operation
 *  missing here is shown by its own name, never as a different operation. */
export const WRITE_OPERATION_LABELS: Record<string, LocalizedText> = {
  create: defineText("Create"),
  update: defineText("Update"),
  move: defineText("Move"),
  remove: defineText("Remove"),
};
