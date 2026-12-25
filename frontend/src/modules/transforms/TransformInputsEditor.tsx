import { useEffect, useMemo, useState } from "react";
import { IconTrash } from "@tabler/icons-react";
import { toast } from "sonner";

import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";
import { updateTransformInputs, type TransformSummary } from "./api";
import {
  inputToDraft,
  draftsToInputs,
  nextAvailableName,
  type DraftInput,
  type DraftInputKind,
} from "./transformInputDrafts";
import { ASSET_KIND_LOGOS } from "@/modules/workspace/runtimeLogos";
import { defineSourceText, useI18n, getActiveLocale } from "@/lib/i18n";

interface InputConnector {
  id: string;
  project_id: string;
  connector_type: string;
  display_name: string;
}

interface InputDataTable {
  id: string;
  project_id: string;
  display_name: string;
  row_count: number | null;
}

interface TransformInputsEditorProps {
  transform: TransformSummary;
  onTransformUpdated: (transform: TransformSummary) => void;
  suggestedConnectorId?: string | null;
  compact?: boolean;
  title?: string;
  description?: string;
  emptyLabel?: string;
}

export function TransformInputsEditor({
  transform,
  onTransformUpdated,
  suggestedConnectorId = null,
  compact = false,
  title = defineSourceText("Inputs"),
  description = defineSourceText(
    "Document queries arrive as DataFrames with content, text, metadata_json, and connector_id columns.",
  ),
  emptyLabel = defineSourceText("No inputs configured."),
}: TransformInputsEditorProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const DataTableLogo = ASSET_KIND_LOGOS.datatable;
  const DocumentLogo = ASSET_KIND_LOGOS.document;

  const [connectors, setConnectors] = useState<InputConnector[]>([]);
  const [tables, setTables] = useState<InputDataTable[]>([]);
  const [drafts, setDrafts] = useState<DraftInput[]>(() =>
    transform.inputs.map(inputToDraft),
  );
  const [loadingAssets, setLoadingAssets] = useState(false);
  const [saving, setSaving] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);

  useEffect(() => {
    setDrafts(transform.inputs.map(inputToDraft));
  }, [transform.inputs]);

  useEffect(() => {
    let cancelled = false;
    setLoadingAssets(true);
    setLoadError(null);
    Promise.all([
      apiFetch<InputConnector[]>(
        `/connectors?project_id=${encodeURIComponent(transform.project_id)}`,
      ),
      apiFetch<InputDataTable[]>(
        `/tables?project_id=${encodeURIComponent(transform.project_id)}`,
      ),
    ])
      .then(([connectorRows, tableRows]) => {
        if (cancelled) return;
        setConnectors(
          connectorRows
            .filter(
              (connector) => connector.project_id === transform.project_id,
            )
            .sort((a, b) => a.display_name.localeCompare(b.display_name)),
        );
        setTables(
          tableRows
            .filter((table) => table.project_id === transform.project_id)
            .sort((a, b) => a.display_name.localeCompare(b.display_name)),
        );
      })
      .catch((err) => {
        if (cancelled) return;
        setLoadError(
          err instanceof Error
            ? err.message
            : defineSourceText("Failed to load inputs"),
        );
      })
      .finally(() => {
        if (!cancelled) setLoadingAssets(false);
      });
    return () => {
      cancelled = true;
    };
  }, [transform.project_id]);

  const defaultConnectorId =
    suggestedConnectorId &&
    connectors.some((connector) => connector.id === suggestedConnectorId)
      ? suggestedConnectorId
      : (connectors[0]?.id ?? "");
  const defaultTableId = tables[0]?.id ?? "";
  const dirty = useMemo(
    () =>
      JSON.stringify(draftsToInputs(drafts)) !==
      JSON.stringify(transform.inputs),
    [drafts, transform.inputs],
  );

  function addDocumentInput() {
    setDrafts((current) => [
      ...current,
      {
        key: crypto.randomUUID(),
        kind: "document_query",
        name: nextAvailableName(current, "documents"),
        datatableId: "",
        connectorId: defaultConnectorId,
        processingStatus: "complete",
        limit: "",
        original: null,
      },
    ]);
  }

  function addDatatableInput() {
    setDrafts((current) => [
      ...current,
      {
        key: crypto.randomUUID(),
        kind: "datatable",
        name: nextAvailableName(current, "input_table"),
        datatableId: defaultTableId,
        connectorId: "",
        processingStatus: "",
        limit: "",
        original: null,
      },
    ]);
  }

  function updateDraft(key: string, patch: Partial<DraftInput>) {
    setDrafts((current) =>
      current.map((draft) =>
        draft.key === key ? { ...draft, ...patch } : draft,
      ),
    );
  }

  async function saveInputs() {
    const nextInputs = draftsToInputs(drafts);
    const invalid = nextInputs.find(
      (input) => input.kind === "datatable" && !input.id,
    );
    if (invalid) {
      toast.error(i18nT("Select a table for every table input"));
      return;
    }
    const invalidQuery = nextInputs.find(
      (input) =>
        input.kind === "document" &&
        (typeof input.where?.connector_id !== "string" ||
          !input.where.connector_id),
    );
    if (invalidQuery) {
      toast.error(i18nT("Select a connector for every document input"));
      return;
    }
    setSaving(true);
    try {
      const saved = await updateTransformInputs(
        transform.id,
        nextInputs,
        transform.version,
      );
      onTransformUpdated(saved);
      toast.success(
        i18nT("Inputs saved as v{value0}", { value0: saved.version }),
      );
    } catch (err) {
      toast.error(
        err instanceof Error ? err.message : i18nT("Failed to save inputs"),
      );
    } finally {
      setSaving(false);
    }
  }

  const rowGridClass = compact
    ? "grid gap-2"
    : "grid gap-2 md:grid-cols-[minmax(0,1fr)_minmax(140px,180px)_auto]";
  const documentGridClass = compact
    ? "mt-2 grid gap-2"
    : "mt-2 grid gap-2 md:grid-cols-[minmax(0,1fr)_minmax(120px,150px)_minmax(90px,110px)]";
  const inputClass = "h-8 min-w-0 max-w-full text-xs";
  const selectClass =
    "h-8 min-w-0 max-w-full rounded-md border border-input bg-background px-2 text-xs";
  const labelClass = "min-w-0 space-y-1 text-xs";

  return (
    <div className={cn("min-w-0 space-y-3", compact && "text-xs")}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="min-w-0">
          <div className="text-sm font-medium">{title}</div>
          <div className="text-muted-foreground text-xs">{description}</div>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={addDocumentInput}
            disabled={loadingAssets || connectors.length === 0}
          >
            <DocumentLogo className="h-3.5 w-4" />
            {i18nT("Document")}
          </Button>
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={addDatatableInput}
            disabled={loadingAssets || tables.length === 0}
          >
            <DataTableLogo className="h-3.5 w-3.5" />
            {i18nT("Table")}
          </Button>
        </div>
      </div>

      {loadError && (
        <div className="rounded-md border border-destructive/40 bg-destructive/10 p-2 text-xs text-destructive">
          {loadError}
        </div>
      )}

      <div className="space-y-2">
        {drafts.length === 0 && (
          <div className="rounded-md border border-dashed p-3 text-sm text-muted-foreground">
            {emptyLabel}
          </div>
        )}
        {drafts.map((draft) => (
          <div
            key={draft.key}
            className="min-w-0 overflow-hidden rounded-md border bg-background p-3 shadow-xs"
            data-testid="transform-input-row"
          >
            <div className={rowGridClass}>
              <label className={labelClass}>
                <span className="text-muted-foreground">{i18nT("Name")}</span>
                <Input
                  value={draft.name}
                  onChange={(event) =>
                    updateDraft(draft.key, { name: event.target.value })
                  }
                  placeholder={
                    draft.kind === "document_query"
                      ? i18nT("documents")
                      : i18nT("input_table")
                  }
                  className={inputClass}
                />
              </label>
              <label className={labelClass}>
                <span className="text-muted-foreground">{i18nT("Type")}</span>
                <select
                  value={draft.kind}
                  onChange={(event) =>
                    updateDraft(draft.key, {
                      kind: event.target.value as DraftInputKind,
                      datatableId:
                        event.target.value === "datatable"
                          ? draft.datatableId || defaultTableId
                          : draft.datatableId,
                      connectorId:
                        event.target.value === "document_query"
                          ? draft.connectorId || defaultConnectorId
                          : draft.connectorId,
                    })
                  }
                  className={selectClass}
                >
                  <option value="document_query">
                    {i18nT("Document query")}
                  </option>
                  <option value="datatable">{i18nT("Data table")}</option>
                  <option value="other">{i18nT("Other")}</option>
                </select>
              </label>
              <Button
                type="button"
                size="icon-sm"
                variant="ghost"
                className="self-end text-muted-foreground hover:text-destructive"
                onClick={() =>
                  setDrafts((current) =>
                    current.filter((candidate) => candidate.key !== draft.key),
                  )
                }
                aria-label={i18nT("Remove {value0}", {
                  value0: draft.name || i18nT("input"),
                })}
              >
                <IconTrash className="h-4 w-4" />
              </Button>
            </div>

            {draft.kind === "document_query" && (
              <div className={documentGridClass}>
                <label className={labelClass}>
                  <span className="text-muted-foreground">
                    {i18nT("Connector")}
                  </span>
                  <select
                    value={draft.connectorId}
                    onChange={(event) =>
                      updateDraft(draft.key, {
                        connectorId: event.target.value,
                      })
                    }
                    className={selectClass}
                  >
                    {connectors.map((connector) => (
                      <option key={connector.id} value={connector.id}>
                        {connector.display_name} · {connector.connector_type}
                      </option>
                    ))}
                  </select>
                </label>
                <label className={labelClass}>
                  <span className="text-muted-foreground">
                    {i18nT("Status")}
                  </span>
                  <select
                    value={draft.processingStatus}
                    onChange={(event) =>
                      updateDraft(draft.key, {
                        processingStatus: event.target.value,
                      })
                    }
                    className={selectClass}
                  >
                    <option value="complete">{i18nT("complete")}</option>
                    <option value="">{i18nT("any")}</option>
                    <option value="pending">{i18nT("pending")}</option>
                    <option value="failed">{i18nT("failed")}</option>
                  </select>
                </label>
                <label className={labelClass}>
                  <span className="text-muted-foreground">
                    {i18nT("Limit")}
                  </span>
                  <Input
                    type="number"
                    min={1}
                    value={draft.limit}
                    onChange={(event) =>
                      updateDraft(draft.key, { limit: event.target.value })
                    }
                    placeholder={i18nT("all")}
                    className={inputClass}
                  />
                </label>
              </div>
            )}

            {draft.kind === "datatable" && (
              <label className="mt-2 block min-w-0 space-y-1 text-xs">
                <span className="text-muted-foreground">{i18nT("Table")}</span>
                <select
                  value={draft.datatableId}
                  onChange={(event) =>
                    updateDraft(draft.key, { datatableId: event.target.value })
                  }
                  className={selectClass}
                >
                  {tables.map((table) => (
                    <option key={table.id} value={table.id}>
                      {table.row_count === null
                        ? table.display_name
                        : i18nRich("{value0} · {value1} rows", {
                            value0: table.display_name,
                            value1:
                              table.row_count.toLocaleString(getActiveLocale()),
                          })}
                    </option>
                  ))}
                </select>
              </label>
            )}

            {draft.kind === "other" && (
              <pre className="mt-2 max-h-32 overflow-auto rounded border bg-muted/30 p-2 text-caption">
                {JSON.stringify(draft.original ?? {}, null, 2)}
              </pre>
            )}
          </div>
        ))}
      </div>

      <div className="flex justify-end">
        <Button
          type="button"
          size="sm"
          onClick={() => void saveInputs()}
          disabled={saving || !dirty}
          data-testid="save-transform-inputs-btn"
        >
          {saving ? i18nT("Saving...") : i18nT("Save inputs")}
        </Button>
      </div>
    </div>
  );
}
