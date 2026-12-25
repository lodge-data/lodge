import type { OperationTypeSummary } from "@/modules/admin/entityTypes/types";

/**
 * Walk an operation's effect schema and collect every distinct
 * `target_property` reference, in first-seen order. These are the fields the
 * operation reads off each target object when it runs, so the propose node's
 * config panel can tell operators "reads subject, recipient_email from each
 * object" before they run it. Generic: no per-operation field names are baked
 * in — it just harvests the schema's `{ "target_property": "X" }` refs wherever
 * they appear (property assignments, canonical names, nested values).
 */
export function collectTargetProperties(
  schema: OperationTypeSummary["effect_schema"],
): string[] {
  const found: string[] = [];
  const seen = new Set<string>();
  const visit = (node: unknown): void => {
    if (Array.isArray(node)) {
      node.forEach(visit);
      return;
    }
    if (!node || typeof node !== "object") return;
    for (const [key, value] of Object.entries(node as Record<string, unknown>)) {
      if (key === "target_property" && typeof value === "string" && value) {
        if (!seen.has(value)) {
          seen.add(value);
          found.push(value);
        }
        continue;
      }
      visit(value);
    }
  };
  visit(schema?.effects ?? []);
  return found;
}
