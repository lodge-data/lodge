import { IconX } from "@tabler/icons-react";
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { defineText, useI18n, type LocalizedText } from "@/lib/i18n";
import { uploadAndRouteFile } from "@/modules/workspace/fileUploadRouting";
import { fetchModelTables, type ModelRun, type ModelVersion, type ProjectModelTable } from "./api";
import {
  declareModelDataset,
  removeModelDataset,
  type DatasetRole,
  type ModelDataset,
} from "./trackingApi";
import { runLabel } from "./trackingPresentation";
import { useModelDatasets } from "./useRunTracking";

const ROLE_LABELS: Record<string, LocalizedText> = {
  train: defineText("Training"),
  evaluation: defineText("Evaluation"),
  context: defineText("Context"),
  prediction: defineText("Prediction"),
};
const ROLES: DatasetRole[] = ["train", "evaluation", "context"];

interface Props {
  projectId: string;
  modelId: string;
  runs: ModelRun[];
  versions: ModelVersion[];
}

/** Every table the model trains, evaluates, or gives context on, and every table its runs wrote. */
export function ModelDatasetsWorkbench({ projectId, modelId, runs, versions }: Props) {
  const { t: i18nT } = useI18n();
  const { datasets, error, reload } = useModelDatasets(modelId, runs);
  const [role, setRole] = useState<DatasetRole>("train");
  const [busy, setBusy] = useState(false);
  const [tables, setTables] = useState<ProjectModelTable[]>([]);
  const [existing, setExisting] = useState("");
  const [expanded, setExpanded] = useState<string | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const versionNumber = (id: string | null) =>
    id ? versions.find((version) => version.id === id)?.version ?? null : null;

  useEffect(() => {
    let active = true;
    void fetchModelTables(projectId)
      .then((rows) => active && setTables(rows))
      .catch(() => active && setTables([]));
    return () => {
      active = false;
    };
  }, [projectId]);

  async function declare(tableId: string) {
    await declareModelDataset(modelId, tableId, role);
    await reload();
  }

  async function upload(file: File) {
    setBusy(true);
    try {
      const outcome = await uploadAndRouteFile(projectId, file);
      const assets = outcome.promotion?.assets.filter((asset) => asset.kind === "datatable") ?? [];
      if (assets.length === 0) {
        throw new Error(
          outcome.conversionError ??
            i18nT("This file is not a table. Upload a CSV or spreadsheet."),
        );
      }
      for (const asset of assets) await declareModelDataset(modelId, asset.id, role);
      await reload();
      toast.success(i18nT("Dataset added"));
    } catch (reason) {
      toast.error(reason instanceof Error ? reason.message : i18nT("Upload failed"));
    } finally {
      setBusy(false);
      if (fileInput.current) fileInput.current.value = "";
    }
  }

  async function attachExisting() {
    if (!existing) return;
    setBusy(true);
    try {
      await declare(existing);
      setExisting("");
    } catch (reason) {
      toast.error(reason instanceof Error ? reason.message : i18nT("Could not add the table"));
    } finally {
      setBusy(false);
    }
  }

  async function remove(linkId: string) {
    try {
      await removeModelDataset(modelId, linkId);
      await reload();
    } catch (reason) {
      toast.error(reason instanceof Error ? reason.message : i18nT("Could not remove the table"));
    }
  }

  const declaredIds = new Set(datasets?.datasets.map((dataset) => dataset.table_id));
  const addable = tables.filter((table) => !declaredIds.has(table.id));

  return (
    <div className="flex h-full min-h-0 flex-col" data-testid="model-datasets">
      <div className="flex h-9 shrink-0 items-center gap-2 border-b px-2 text-xs">
          <select
            aria-label={i18nT("Dataset role")}
            className="h-6 border bg-background px-1"
            value={role}
            onChange={(event) => setRole(event.target.value as DatasetRole)}
          >
            {ROLES.map((item) => (
              <option key={item} value={item}>
                {i18nT(ROLE_LABELS[item])}
              </option>
            ))}
          </select>
          <input
            ref={fileInput}
            type="file"
            accept=".csv,.tsv,.xlsx,.xls,.ods,.parquet"
            className="hidden"
            data-testid="dataset-file-input"
            onChange={(event) => {
              const file = event.target.files?.[0];
              if (file) void upload(file);
            }}
          />
          <Button size="sm" disabled={busy} onClick={() => fileInput.current?.click()}>
            {busy ? i18nT("Working…") : i18nT("Upload dataset")}
          </Button>
          <select
            aria-label={i18nT("Existing table")}
            className="h-6 min-w-0 max-w-56 border bg-background px-1"
            value={existing}
            onChange={(event) => setExisting(event.target.value)}
          >
            <option value="">{i18nT("Existing table…")}</option>
            {addable.map((table) => (
              <option key={table.id} value={table.id}>
                {table.display_name}
              </option>
            ))}
          </select>
          <Button size="sm" variant="outline" disabled={busy || !existing} onClick={() => void attachExisting()}>
            {i18nT("Add")}
          </Button>
      </div>
      <div className="min-h-0 flex-1 overflow-auto p-3">
        {error ? <p className="mb-2 text-xs text-destructive">{error}</p> : null}
        {datasets === null ? (
          <div className="h-24 animate-pulse bg-muted/40" data-testid="datasets-loading" />
        ) : (
          <>
            <h3 className="mb-1 text-xs font-semibold">{i18nT("Datasets")}</h3>
            {datasets.datasets.length === 0 ? (
              <p className="border-y py-3 text-xs text-muted-foreground" data-testid="datasets-empty">
                {i18nT("No datasets yet. Upload a table or add one from this project.")}
              </p>
            ) : (
              <div className="border-y">
                {datasets.datasets.map((dataset) => (
                  <DatasetRow
                    key={dataset.table_id}
                    projectId={projectId}
                    dataset={dataset}
                    runs={runs}
                    versionNumber={versionNumber}
                    open={expanded === dataset.table_id}
                    onToggle={() =>
                      setExpanded(expanded === dataset.table_id ? null : dataset.table_id)
                    }
                    onRemove={remove}
                  />
                ))}
              </div>
            )}
            <h3 className="mb-1 mt-4 text-xs font-semibold">{i18nT("Outputs")}</h3>
            {datasets.outputs.length === 0 ? (
              <p className="border-y py-3 text-xs text-muted-foreground" data-testid="outputs-empty">
                {i18nT("Tables written by runs appear here.")}
              </p>
            ) : (
              <table className="w-full table-fixed border-y text-left text-xs" data-testid="outputs-table">
                <thead className="text-muted-foreground">
                  <tr className="border-b">
                    <th className="w-[40%] px-2 py-1 font-medium">{i18nT("Table")}</th>
                    <th className="w-[15%] px-2 py-1 font-medium">{i18nT("Rows")}</th>
                    <th className="w-[30%] px-2 py-1 font-medium">{i18nT("Produced by")}</th>
                    <th className="w-[15%] px-2 py-1 font-medium">{i18nT("Version")}</th>
                  </tr>
                </thead>
                <tbody>
                  {datasets.outputs.map((output) => {
                    const run = runs.find((item) => item.id === output.run_id);
                    const number = versionNumber(output.model_version_id);
                    return (
                      <tr key={output.run_id} className="border-b last:border-b-0">
                        <td className="truncate px-2 py-1">
                          <Link
                            className="font-medium hover:underline"
                            to={`/projects/${projectId}/tables/${output.table_id}`}
                          >
                            {output.display_name}
                          </Link>
                        </td>
                        <td className="px-2 py-1">{output.row_count.toLocaleString()}</td>
                        <td className="truncate px-2 py-1 capitalize">
                          {run ? runLabel(run) : output.run_id.slice(0, 8)}
                        </td>
                        <td className="px-2 py-1">{number === null ? "—" : i18nT("v{value0}", { value0: number })}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            )}
          </>
        )}
      </div>
    </div>
  );
}

interface RowProps {
  projectId: string;
  dataset: ModelDataset;
  runs: ModelRun[];
  versionNumber: (id: string | null) => number | null;
  open: boolean;
  onToggle: () => void;
  onRemove: (linkId: string) => void;
}

function DatasetRow({ projectId, dataset, runs, versionNumber, open, onToggle, onRemove }: RowProps) {
  const { t: i18nT } = useI18n();
  const roles = new Set<string>([
    ...dataset.declared.map((link) => link.role),
    ...dataset.uses.map((use) => use.role),
  ]);
  return (
    <div className="border-b last:border-b-0" data-testid="dataset-row">
      <div className="flex items-center gap-2 px-2 py-1.5 text-xs">
        <Link
          className="min-w-0 flex-1 truncate font-medium hover:underline"
          to={`/projects/${projectId}/tables/${dataset.table_id}`}
        >
          {dataset.display_name}
        </Link>
        <span className="shrink-0 text-muted-foreground">
          {i18nT("{value0} rows", { value0: dataset.row_count.toLocaleString() })}
        </span>
        <span className="flex shrink-0 gap-1">
          {[...roles].map((role) => {
            const link = dataset.declared.find((item) => item.role === role);
            return (
              <span key={role} className="inline-flex items-center border px-1.5 py-0.5 text-caption">
                {i18nT(ROLE_LABELS[role] ?? defineText("Other"))}
                {link ? (
                  <Tooltip>
                    <TooltipTrigger asChild>
                      <button
                        type="button"
                        className="ml-1 text-muted-foreground hover:text-foreground"
                        aria-label={i18nT("Remove {value0} role", {
                          value0: i18nT(ROLE_LABELS[role]),
                        })}
                        onClick={() => onRemove(link.id)}
                      >
                        <IconX className="h-3 w-3" />
                      </button>
                    </TooltipTrigger>
                    <TooltipContent>{i18nT("Remove this role")}</TooltipContent>
                  </Tooltip>
                ) : null}
              </span>
            );
          })}
        </span>
        <button
          type="button"
          className="shrink-0 text-muted-foreground hover:text-foreground disabled:opacity-50"
          disabled={dataset.uses.length === 0}
          aria-expanded={open}
          onClick={onToggle}
        >
          {i18nT("{value0} runs", { value0: new Set(dataset.uses.map((use) => use.run_id)).size })}
        </button>
      </div>
      {open ? (
        <ul className="border-t bg-muted/10 px-2 py-1 text-caption" data-testid="dataset-uses">
          {dataset.uses.map((use) => {
            const run = runs.find((item) => item.id === use.run_id);
            const number = versionNumber(use.model_version_id);
            return (
              <li key={`${use.run_id}-${use.role}`} className="flex gap-3 py-0.5">
                <span className="w-28 truncate capitalize">
                  {run ? runLabel(run) : use.run_id.slice(0, 8)}
                </span>
                <span className="w-20">{i18nT(ROLE_LABELS[use.role] ?? defineText("Other"))}</span>
                <span className="w-16 capitalize text-muted-foreground">{use.run_status}</span>
                <span className="w-24 text-muted-foreground">
                  {use.row_count === null ? "—" : i18nT("{value0} rows", { value0: use.row_count.toLocaleString() })}
                </span>
                <span className="text-muted-foreground">{number === null ? "" : i18nT("v{value0}", { value0: number })}</span>
              </li>
            );
          })}
        </ul>
      ) : null}
    </div>
  );
}
