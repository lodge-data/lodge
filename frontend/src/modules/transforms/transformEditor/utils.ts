import type { TransformSummary } from "../api";

export function isTransformSummary(value: unknown): value is TransformSummary {
  if (!value || typeof value !== "object") return false;
  const transform = value as Partial<TransformSummary>;
  return (
    typeof transform.id === "string" &&
    typeof transform.display_name === "string" &&
    typeof transform.kind === "string" &&
    typeof transform.operation_kind === "string" &&
    typeof transform.source_code === "string" &&
    typeof transform.version === "number"
  );
}
