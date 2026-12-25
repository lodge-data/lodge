export interface EvaluationSeek {
  seconds: number;
}

export interface EvaluationComparison {
  label: string;
  prediction: string;
  actual: string;
  kind: "value" | "time" | "image";
}

export interface EvaluationMedia {
  kind: "video" | "image";
  asset_column: string;
  time_column?: string;
}

export interface EvaluationResult {
  schema_version: 1;
  table_id: string;
  transaction_id: string;
  row_count: number;
  structured_columns?: string[];
  comparisons: EvaluationComparison[];
  case_id_column?: string;
  context_columns: string[];
  media?: EvaluationMedia;
}

/** Table storage can return structured cells as serialized values. */
export function evaluationValue(value: unknown): unknown {
  if (typeof value === "string" && /^[{[]/.test(value.trim())) {
    try {
      const decoded: unknown = JSON.parse(value);
      if (decoded && typeof decoded === "object") return decoded;
    } catch {
      /* A literal text answer, not a serialized cell. */
    }
  }
  return value;
}

function canonical(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(canonical);
  if (value && typeof value === "object") {
    return Object.fromEntries(
      Object.entries(value)
        .sort(([a], [b]) => a.localeCompare(b))
        .map(([key, item]) => [key, canonical(item)]),
    );
  }
  return value;
}

export function comparisonOutcome(
  prediction: unknown,
  actual: unknown,
): "missing" | "match" | "different" {
  if (actual == null || prediction == null) return "missing";
  return JSON.stringify(canonical(prediction)) ===
    JSON.stringify(canonical(actual))
    ? "match"
    : "different";
}

export function evaluationPreview(value: unknown): string {
  const decoded = value;
  if (decoded == null) return "—";
  if (Array.isArray(decoded)) return `${decoded.length} items`;
  if (typeof decoded === "object") return Object.keys(decoded).join(", ");
  return String(decoded);
}
