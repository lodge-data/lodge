import { useEffect, useState } from "react";
import { apiFetch } from "@/api/client";
import {
  AGGREGATION_FUNCTIONS,
  FILTER_OPERATORS,
  OPERATORS_LIST_VALUE,
  OPERATORS_NO_VALUE,
  type AggregationFunction,
  type AggregationInput,
  type FilterClauseInput,
  type FilterOperator,
  type FilterSpec,
} from "./filterSpec";
import { defineSourceText, useI18n } from "@/lib/i18n";

interface DataTableSummary {
  id: string;
  display_name: string;
  pg_table_name: string;
  columns: { name: string; type: string }[];
}

interface FilterSpecBuilderProps {
  projectId: string;
  /** Called when the user clicks "Create transform" with a
   * fully-validated spec + display_name. Parent owns the
   * actual POST to ``/from-filter-spec`` so error rendering +
   * post-create navigation stay close to the page-level
   * concerns. */
  onSubmit: (
    displayName: string,
    spec: FilterSpec,
    description: string | null,
  ) => Promise<void>;
  /** Disable the submit button while the parent's POST is in
   * flight so a double-click can't create two transforms. */
  submitting: boolean;
}

const _emptyFilter = (): FilterClauseInput => ({
  column: "",
  operator: "eq",
  value: "",
});

const _emptyAggregation = (): AggregationInput => ({
  function: "count",
  column: "*",
  alias: "count",
});

export function FilterSpecBuilder({
  projectId,
  onSubmit,
  submitting,
}: FilterSpecBuilderProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [tables, setTables] = useState<DataTableSummary[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [sourceId, setSourceId] = useState<string>("");
  const [displayName, setDisplayName] = useState("");
  const [description, setDescription] = useState("");
  const [filters, setFilters] = useState<FilterClauseInput[]>([]);
  const [groupBy, setGroupBy] = useState<string[]>([]);
  const [aggregations, setAggregations] = useState<AggregationInput[]>([]);
  const [limit, setLimit] = useState<number>(1000);

  // Fetch the project's datatables for the source picker. The
  // listing endpoint lives at ``/tables?project_id=...`` (project
  // scope is a query param, not a path segment) — the previous
  // ``/projects/{id}/tables`` URL 404'd and surfaced as "Not
  // Found" right where the source picker should have rendered.
  useEffect(() => {
    if (!projectId) return;
    const controller = new AbortController();
    let cancelled = false;
    apiFetch<DataTableSummary[]>(
      `/tables?project_id=${encodeURIComponent(projectId)}`,
      { signal: controller.signal },
    )
      .then((rows) => {
        if (!cancelled) setTables(rows);
      })
      .catch((err) => {
        if (cancelled) return;
        if (err?.name === "AbortError") return;
        setLoadError(err?.message ?? defineSourceText("Failed to load datatables"));
      });
    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [projectId]);

  const source = tables?.find((t) => t.id === sourceId);
  const sourceColumns = source?.columns.map((c) => c.name) ?? [];

  const canSubmit =
    !submitting &&
    sourceId !== "" &&
    displayName.trim().length > 0 &&
    // For each filter row, column must be picked + value rules met.
    // Note: ``in`` value is stored as a comma-separated string
    // in form state until ``buildSpec`` splits it. Treat any
    // non-empty trimmed string as valid here — buildSpec
    // performs the actual split + filter-empties.
    filters.every(
      (f) =>
        f.column !== "" &&
        (OPERATORS_NO_VALUE.has(f.operator) ||
          (OPERATORS_LIST_VALUE.has(f.operator)
            ? typeof f.value === "string"
              ? f.value.trim().length > 0
              : Array.isArray(f.value) && f.value.length > 0
            : f.value !== "" && f.value !== undefined && f.value !== null)),
    ) &&
    aggregations.every((a) => a.alias.trim() !== "" && a.column !== "");

  const buildSpec = (): FilterSpec => ({
    source_datatable_id: sourceId,
    filters: filters.map((f) => {
      if (OPERATORS_NO_VALUE.has(f.operator)) {
        return { column: f.column, operator: f.operator };
      }
      if (OPERATORS_LIST_VALUE.has(f.operator)) {
        // Value is a comma-separated string the user typed —
        // split + trim. Backend rejects empty list. Coerce
        // each item to ``Number`` if it parses cleanly so an
        // ``in`` filter on an integer column doesn't send
        // string literals (which Postgres would reject at
        // /run time on a typed column). Falls back to string
        // for non-numeric items so text ``in`` lists still
        // work.
        const raw = typeof f.value === "string" ? f.value : "";
        const items: (string | number)[] = raw
          .split(",")
          .map((s) => s.trim())
          .filter((s) => s !== "")
          .map((s) => {
            const n = Number(s);
            // ``Number("")`` is 0; ``Number("abc")`` is NaN.
            // Use isFinite to reject NaN; check against
            // String(n)===s to catch leading-zero cases like
            // "007" that parse to 7 but the operator likely
            // meant the literal string.
            if (Number.isFinite(n) && String(n) === s) return n;
            return s;
          });
        return { column: f.column, operator: f.operator, value: items };
      }
      return { column: f.column, operator: f.operator, value: f.value };
    }),
    group_by: groupBy.filter((c) => c !== ""),
    aggregations,
    limit,
  });

  const handleSubmit = async () => {
    if (!canSubmit) return;
    await onSubmit(displayName.trim(), buildSpec(), description.trim() || null);
  };

  if (loadError) {
    return (
      <div
        className="rounded border border-destructive/40 bg-destructive/10 p-4 text-destructive"
        data-testid="filter-spec-load-error"
      >
        {loadError}
      </div>
    );
  }

  if (tables === null) {
    return (
      <div className="text-muted-foreground">
        {i18nT("Loading datatables…")}
      </div>
    );
  }

  if (tables.length === 0) {
    return (
      <div
        className="rounded border border-amber-300 bg-amber-50 p-4 text-amber-900 dark:border-amber-700 dark:bg-amber-900/20 dark:text-amber-200"
        data-testid="filter-spec-no-tables"
      >
        {i18nT(
          "No datatables in this project yet. Upload one before authoring a filter transform.",
        )}
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-6" data-testid="filter-spec-builder">
      {/* Display name + description */}
      <fieldset className="flex flex-col gap-2">
        <label className="text-sm font-medium">{i18nT("Transform name")}</label>
        <input
          type="text"
          className="rounded border px-3 py-2 text-sm"
          value={displayName}
          onChange={(e) => setDisplayName(e.target.value)}
          placeholder={i18nT("e.g. adults_only")}
          data-testid="display-name-input"
        />
        <label className="text-sm font-medium">
          {i18nT("Description (optional)")}
        </label>
        <textarea
          className="rounded border px-3 py-2 text-sm"
          rows={2}
          value={description}
          onChange={(e) => setDescription(e.target.value)}
          data-testid="description-input"
        />
      </fieldset>

      {/* Source picker */}
      <fieldset className="flex flex-col gap-2">
        <label className="text-sm font-medium">
          {i18nT("Source datatable")}
        </label>
        <select
          className="rounded border px-3 py-2 text-sm"
          value={sourceId}
          onChange={(e) => setSourceId(e.target.value)}
          data-testid="source-select"
        >
          <option value="">{i18nT("— pick a datatable —")}</option>
          {tables.map((t) => (
            <option key={t.id} value={t.id}>
              {t.display_name}
            </option>
          ))}
        </select>
        {source && (
          <div className="text-xs text-muted-foreground">
            {i18nRich("Columns: {value0}", {
              value0: source.columns.map((c) => c.name).join(", "),
            })}
          </div>
        )}
      </fieldset>

      {/* Filters */}
      <fieldset className="flex flex-col gap-2">
        <div className="flex items-center justify-between">
          <label className="text-sm font-medium">
            {i18nT("Filters (AND-combined)")}
          </label>
          <button
            type="button"
            className="rounded border px-2 py-1 text-xs hover:bg-secondary"
            onClick={() => setFilters((prev) => [...prev, _emptyFilter()])}
            disabled={!source}
            data-testid="add-filter-btn"
          >
            {i18nT("+ Add filter")}
          </button>
        </div>
        {filters.map((f, idx) => (
          <FilterRow
            key={idx}
            filter={f}
            columns={sourceColumns}
            onChange={(next) =>
              setFilters((prev) => prev.map((p, i) => (i === idx ? next : p)))
            }
            onRemove={() =>
              setFilters((prev) => prev.filter((_, i) => i !== idx))
            }
          />
        ))}
      </fieldset>

      {/* Group by + aggregations */}
      <fieldset className="flex flex-col gap-2">
        <div className="flex items-center justify-between">
          <label className="text-sm font-medium">
            {i18nT("Group by + aggregate")}
          </label>
          <button
            type="button"
            className="rounded border px-2 py-1 text-xs hover:bg-secondary"
            onClick={() =>
              setAggregations((prev) => [...prev, _emptyAggregation()])
            }
            disabled={!source}
            data-testid="add-aggregation-btn"
          >
            {i18nT("+ Add aggregation")}
          </button>
        </div>
        {aggregations.length > 0 && (
          <div className="flex flex-col gap-2">
            <div className="text-xs text-muted-foreground">
              {i18nT("Group by columns (comma-separated, optional):")}
            </div>
            <input
              type="text"
              className="rounded border px-2 py-1 text-xs"
              value={groupBy.join(", ")}
              onChange={(e) =>
                setGroupBy(
                  e.target.value
                    .split(",")
                    .map((s) => s.trim())
                    .filter((s) => s !== ""),
                )
              }
              placeholder={i18nT("e.g. category, region")}
              data-testid="group-by-input"
            />
          </div>
        )}
        {aggregations.map((a, idx) => (
          <AggregationRow
            key={idx}
            aggregation={a}
            columns={sourceColumns}
            onChange={(next) =>
              setAggregations((prev) =>
                prev.map((p, i) => (i === idx ? next : p)),
              )
            }
            onRemove={() =>
              setAggregations((prev) => prev.filter((_, i) => i !== idx))
            }
          />
        ))}
      </fieldset>

      {/* Limit */}
      <fieldset className="flex flex-col gap-2">
        <label className="text-sm font-medium">
          {i18nT("Limit (max rows)")}
        </label>
        <input
          type="number"
          min={1}
          max={100000}
          className="rounded border px-3 py-2 text-sm"
          value={limit}
          onChange={(e) => setLimit(Number(e.target.value))}
          data-testid="limit-input"
        />
      </fieldset>

      <button
        type="button"
        className="self-start rounded bg-primary px-4 py-2 text-sm font-medium text-primary-foreground disabled:opacity-50"
        disabled={!canSubmit}
        onClick={handleSubmit}
        data-testid="submit-btn"
      >
        {submitting ? i18nT("Creating…") : i18nT("Create transform")}
      </button>
    </div>
  );
}

function FilterRow({
  filter,
  columns,
  onChange,
  onRemove,
}: {
  filter: FilterClauseInput;
  columns: string[];
  onChange: (next: FilterClauseInput) => void;
  onRemove: () => void;
}) {
  const { t: i18nT } = useI18n();
  const noValue = OPERATORS_NO_VALUE.has(filter.operator);
  const listValue = OPERATORS_LIST_VALUE.has(filter.operator);
  const valueAsString = Array.isArray(filter.value)
    ? filter.value.join(", ")
    : filter.value === undefined || filter.value === null
      ? ""
      : String(filter.value);

  return (
    <div className="flex flex-wrap items-center gap-2" data-testid="filter-row">
      <select
        className="rounded border px-2 py-1 text-xs"
        value={filter.column}
        onChange={(e) => onChange({ ...filter, column: e.target.value })}
      >
        <option value="">{i18nT("— column —")}</option>
        {columns.map((c) => (
          <option key={c} value={c}>
            {c}
          </option>
        ))}
      </select>
      <select
        className="rounded border px-2 py-1 text-xs"
        value={filter.operator}
        onChange={(e) =>
          onChange({
            ...filter,
            operator: e.target.value as FilterOperator,
            // Clear value when transitioning to a no-value op.
            value: OPERATORS_NO_VALUE.has(e.target.value as FilterOperator)
              ? undefined
              : "",
          })
        }
      >
        {FILTER_OPERATORS.map((op) => (
          <option key={op.value} value={op.value}>
            {i18nT(op.label)}
          </option>
        ))}
      </select>
      {!noValue && (
        <input
          type="text"
          className="flex-1 rounded border px-2 py-1 text-xs"
          value={valueAsString}
          placeholder={listValue ? i18nT("comma-separated") : i18nT("value")}
          onChange={(e) => onChange({ ...filter, value: e.target.value })}
        />
      )}
      <button
        type="button"
        className="rounded border px-2 py-1 text-xs text-destructive hover:bg-destructive/10"
        onClick={onRemove}
        aria-label={i18nT("Remove filter")}
      >
        ×
      </button>
    </div>
  );
}

function AggregationRow({
  aggregation,
  columns,
  onChange,
  onRemove,
}: {
  aggregation: AggregationInput;
  columns: string[];
  onChange: (next: AggregationInput) => void;
  onRemove: () => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div
      className="flex flex-wrap items-center gap-2"
      data-testid="aggregation-row"
    >
      <select
        className="rounded border px-2 py-1 text-xs"
        value={aggregation.function}
        onChange={(e) =>
          onChange({
            ...aggregation,
            function: e.target.value as AggregationFunction,
          })
        }
      >
        {AGGREGATION_FUNCTIONS.map((fn) => (
          <option key={fn.value} value={fn.value}>
            {i18nT(fn.label)}
          </option>
        ))}
      </select>
      <select
        className="rounded border px-2 py-1 text-xs"
        value={aggregation.column}
        onChange={(e) => onChange({ ...aggregation, column: e.target.value })}
      >
        <option value="*">*</option>
        {columns.map((c) => (
          <option key={c} value={c}>
            {c}
          </option>
        ))}
      </select>
      <span className="text-xs text-muted-foreground">{i18nT("as")}</span>
      <input
        type="text"
        className="rounded border px-2 py-1 text-xs"
        value={aggregation.alias}
        onChange={(e) => onChange({ ...aggregation, alias: e.target.value })}
        placeholder={i18nT("alias")}
      />
      <button
        type="button"
        className="rounded border px-2 py-1 text-xs text-destructive hover:bg-destructive/10"
        onClick={onRemove}
        aria-label={i18nT("Remove aggregation")}
      >
        ×
      </button>
    </div>
  );
}
