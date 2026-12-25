import { apiFetch } from "@/api/client";
import { libraryFolderHeaders } from "@/api/libraryFolder";
import { defineText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

export type FilterOperator =
  | "eq"
  | "ne"
  | "lt"
  | "le"
  | "gt"
  | "ge"
  | "is_null"
  | "is_not_null"
  | "like"
  | "ilike"
  | "in";

export const FILTER_OPERATORS: {
  value: FilterOperator;
  label: LocalizedText;
}[] = [
  { value: "eq", label: "=" },
  { value: "ne", label: "≠" },
  { value: "lt", label: "<" },
  { value: "le", label: "≤" },
  { value: "gt", label: ">" },
  { value: "ge", label: "≥" },
  { value: "like", label: defineText("LIKE") },
  { value: "ilike", label: defineText("ILIKE") },
  { value: "in", label: defineText("in (list)") },
  { value: "is_null", label: defineText("is null") },
  { value: "is_not_null", label: defineText("is not null") },
];

export const OPERATORS_NO_VALUE = new Set<FilterOperator>([
  "is_null",
  "is_not_null",
]);

export const OPERATORS_LIST_VALUE = new Set<FilterOperator>(["in"]);

export type AggregationFunction =
  | "count"
  | "count_distinct"
  | "sum"
  | "avg"
  | "min"
  | "max";

export const AGGREGATION_FUNCTIONS: {
  value: AggregationFunction;
  label: LocalizedText;
}[] = [
  { value: "count", label: defineText("count") },
  { value: "count_distinct", label: defineText("count distinct") },
  { value: "sum", label: defineText("sum") },
  { value: "avg", label: defineText("avg") },
  { value: "min", label: defineText("min") },
  { value: "max", label: defineText("max") },
];

export interface FilterClauseInput {
  column: string;
  operator: FilterOperator;
  /** Single value for unary operators; list for `in`; absent
   * for `is_null` / `is_not_null`. The form builder normalizes
   * the user's text input into the right shape on submit. */
  value?: string | number | boolean | null | (string | number)[];
}

export interface AggregationInput {
  function: AggregationFunction;
  column: string; // "*" valid for count
  alias: string;
}

export interface FilterSpec {
  source_datatable_id: string;
  filters: FilterClauseInput[];
  group_by: string[];
  aggregations: AggregationInput[];
  limit?: number;
}

export interface CreateFromFilterSpecPayload {
  display_name: string;
  description?: LocalizedText;
  spec: FilterSpec;
}

export interface TransformReadResponse {
  id: string;
  project_id: string;
  display_name: string;
  kind: string;
  operation_kind: string;
  operation_config: Record<string, unknown>;
  source_code: string;
  inputs: { name: string; kind: string; id: string }[];
}

export async function createTransformFromFilterSpec(
  projectId: string,
  payload: CreateFromFilterSpecPayload,
  signal?: AbortSignal,
  folderId?: string,
): Promise<TransformReadResponse> {
  return apiFetch<TransformReadResponse>(
    `/projects/${projectId}/transforms/from-filter-spec`,
    {
      method: "POST",
      body: JSON.stringify(payload),
      headers: libraryFolderHeaders(folderId),
      signal,
    },
  );
}
