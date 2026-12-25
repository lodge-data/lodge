import { IconPlus, IconTrash, IconX } from "@tabler/icons-react";
import { useMemo, useState, type FormEvent } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { CompactIconButton } from "@/components/ui/compact-icon-button";
import { Input } from "@/components/ui/input";
import { useI18n } from "@/lib/i18n";
import {
  type ModelAsset,
  type ModelDeployment,
  type ModelServingProfile,
} from "./api";
import { ModelStartupNotice } from "./ModelStartupNotice";
import { formatMicroUsd } from "./format";
import {
  coerceModelRows,
  displayExtractionValue,
  displayModelValue,
  emptyModelInputRow,
  ModelInputCoercionError,
  modelInputColumns,
} from "./modelInferencePresentation";
import { useModelInference } from "./useModelInference";

const fieldClass =
  "h-8 rounded border border-input bg-background px-2 text-xs focus:outline-none focus:ring-2 focus:ring-ring";

interface Props {
  model: ModelAsset;
  deployments: ModelDeployment[];
  profiles?: ModelServingProfile[];
}

export function ModelInferenceTester({
  model,
  deployments,
  profiles = [],
}: Props) {
  const { t: i18nT } = useI18n();
  const readyDeployments = deployments.filter(
    (deployment) => deployment.status === "ready",
  );
  const [selectedId, setSelectedId] = useState(readyDeployments[0]?.id ?? "");
  const [inputRows, setInputRows] = useState([emptyModelInputRow(model)]);
  const [documentText, setDocumentText] = useState("");
  const [instructions, setInstructions] = useState("");
  const extractor = (model.release_policy?.entity_extractor as { enabled?: boolean } | undefined)?.enabled === true;
  const inference = useModelInference(model.id);
  const { result } = inference;
  const startedAt = inference.active?.startedAt;
  const inferring = startedAt !== undefined;
  const [inferenceError, setInferenceError] = useState<string | null>(null);
  const inputColumns = modelInputColumns(model);
  const selected =
    readyDeployments.find((deployment) => deployment.id === selectedId) ??
    readyDeployments[0] ??
    null;
  const predictionColumns = useMemo(
    () =>
      Array.from(
        new Set(result?.predictions.flatMap((row) => Object.keys(row)) ?? []),
      ),
    [result],
  );

  function infer(event: FormEvent) {
    event.preventDefault();
    if (!selected || inferring) return;
    setInferenceError(null);
    try {
      if (extractor && !documentText.trim()) {
        throw new Error(i18nT("Enter document text"));
      }
      const rows = extractor
        ? [{ messages: [
            ...(instructions.trim() ? [{ role: "system", content: instructions }] : []),
            { role: "user", content: documentText },
          ] }]
        : coerceModelRows(model, inputRows);
      inference.run(selected.id, rows);
    } catch (error) {
      const message =
        error instanceof ModelInputCoercionError
          ? i18nT("Row {value0}: {value1} must be a number", {
              value0: error.rowNumber,
              value1: error.columnName,
            })
          : error instanceof Error
            ? error.message
            : i18nT("Inference failed");
      setInferenceError(message);
      toast.error(message);
    }
  }

  return (
    <>
      <form className="p-2" onSubmit={infer}>
        <div className="mb-2 flex items-center gap-2">
          <strong className="text-xs">{i18nT("Test live model")}</strong>
          <select
            className={`${fieldClass} ml-auto h-7 max-w-64`}
            aria-label={i18nT("Ready deployment")}
            disabled={inferring}
            value={selected?.id ?? ""}
            onChange={(event) => setSelectedId(event.target.value)}
          >
            {readyDeployments.map((deployment) => (
              <option key={deployment.id} value={deployment.id}>
                {deployment.channel} · {deployment.id.slice(0, 8)}
              </option>
            ))}
          </select>
          <Button size="sm" className="h-7" disabled={!selected || inferring}>
            {inferring ? i18nT("Running…") : i18nT("Run prediction")}
          </Button>
          {inferring ? (
            <CompactIconButton type="button" label={i18nT("Cancel prediction")} disabled={inference.cancelPending} onClick={inference.cancel}>
              <IconX className="h-3.5 w-3.5" />
            </CompactIconButton>
          ) : null}
        </div>
        {selected ? (
          <div className="mb-2" aria-busy={inferring}>
            <ModelStartupNotice
              m3={
                profiles.find(
                  (profile) => profile.id === selected.serving_profile_id,
                )?.runtime_kind === "lodge_m3_resolver"
              }
              startedAt={startedAt}
            />
          </div>
        ) : null}
        {inferring || inference.status?.error_code === "inference_cancelled" ? (
          <p className="mb-2 text-xs text-muted-foreground" role="status">
            {inference.cancelPending ? i18nT("Cancelling prediction…") :
              inference.status?.error_code === "inference_cancelled" ? i18nT("Prediction cancelled") :
              inference.status?.phase === "running_local" ? i18nT("Running on tenant runner") :
              inference.status?.phase === "running_azure" ?
                (inference.status.fallback_reason ? i18nT("Running on Azure after local runner was unavailable") : i18nT("Running on Azure")) :
                i18nT("Waiting for tenant runner")}
          </p>
        ) : null}
        {inferenceError || inference.error ? (
          <p className="mb-2 text-xs text-destructive" role="alert">
            {inferenceError ?? inference.error}
          </p>
        ) : null}
        {extractor ? (
          <div className="grid gap-2 text-xs">
            <label className="grid gap-1">
              {i18nT("Extraction instructions")}
              <textarea className="min-h-16 w-full rounded border bg-background p-2" disabled={inferring} value={instructions} onChange={(event) => setInstructions(event.target.value)} />
            </label>
            <label className="grid gap-1">
              {i18nT("Document text")}
              <textarea className="min-h-32 w-full rounded border bg-background p-2" disabled={inferring} required value={documentText} onChange={(event) => setDocumentText(event.target.value)} />
            </label>
          </div>
        ) : (<>
        <div className="max-h-60 overflow-auto border">
          <table className="w-full text-left text-xs">
            <thead className="sticky top-0 bg-background">
              <tr className="border-b">
                <th className="w-10 px-2 py-1 font-medium">#</th>
                {inputColumns.map((column) => (
                  <th
                    key={column.name}
                    className="min-w-36 px-2 py-1 font-medium"
                  >
                    {column.name}
                  </th>
                ))}
                <th className="w-10" />
              </tr>
            </thead>
            <tbody>
              {inputRows.map((row, rowIndex) => (
                <tr key={rowIndex} className="border-b">
                  <td className="px-2 text-muted-foreground">{rowIndex + 1}</td>
                  {inputColumns.map((column) => {
                    const type = (
                      column.dtype ??
                      column.type ??
                      ""
                    ).toLowerCase();
                    const update = (value: string) =>
                      setInputRows((current) =>
                        current.map((item, index) =>
                          index === rowIndex
                            ? { ...item, [column.name]: value }
                            : item,
                        ),
                      );
                    return (
                      <td key={column.name} className="p-1">
                        {type.includes("bool") ? (
                          <select
                            className={`${fieldClass} w-full`}
                            disabled={inferring}
                            aria-label={i18nT("Row {value0}: {value1}", { value0: rowIndex + 1, value1: column.name })}
                            value={row[column.name]}
                            onChange={(event) => update(event.target.value)}
                          >
                            <option value="false">{i18nT("false")}</option>
                            <option value="true">{i18nT("true")}</option>
                          </select>
                        ) : (
                          <Input
                            className="h-7 min-w-32 text-xs"
                            disabled={inferring}
                            aria-label={i18nT("Row {value0}: {value1}", { value0: rowIndex + 1, value1: column.name })}
                            type={
                              ["int", "float", "double", "number"].some(
                                (name) => type.includes(name),
                              )
                                ? "number"
                                : "text"
                            }
                            value={row[column.name] ?? ""}
                            onChange={(event) => update(event.target.value)}
                          />
                        )}
                      </td>
                    );
                  })}
                  <td className="p-1 text-right">
                    <CompactIconButton
                      type="button"
                      label={i18nT("Remove row")}
                      disabled={inputRows.length === 1 || inferring}
                      onClick={() =>
                        setInputRows((current) =>
                          current.filter((_, index) => index !== rowIndex),
                        )
                      }
                    >
                      <IconTrash className="h-3.5 w-3.5" />
                    </CompactIconButton>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <Button
          type="button"
          size="sm"
          variant="ghost"
          className="mt-1 h-7"
          disabled={inferring}
          onClick={() =>
            setInputRows((current) => [...current, emptyModelInputRow(model)])
          }
        >
          <IconPlus className="h-3.5 w-3.5" />
          {i18nT("Add row")}
        </Button>
        </>)}
      </form>
      {result ? (
        <div className="border-t p-2">
          <div className="mb-1 flex flex-wrap gap-x-4 text-caption text-muted-foreground">
            <span>
              {i18nT("Cost")}: {formatMicroUsd(result.accrued_cost_microusd)}
            </span>
            {typeof result.telemetry.model_load_ms === "number" &&
            result.telemetry.model_load_ms > 0 ? (
              <span>
                {i18nT("Last model startup: {minutes}m {seconds}s", {
                  minutes: Math.floor(result.telemetry.model_load_ms / 60_000),
                  seconds: Math.floor(
                    (result.telemetry.model_load_ms % 60_000) / 1_000,
                  ),
                })}
              </span>
            ) : null}
            {typeof result.telemetry.inference_ms === "number" ? (
              <span>
                {i18nT("Prediction time: {seconds}s", {
                  seconds: (result.telemetry.inference_ms / 1_000).toFixed(1),
                })}
              </span>
            ) : null}
            {Object.entries(result.telemetry)
              .filter(
                ([key]) =>
                  !["model_load_ms", "inference_ms", "cold_start"].includes(
                    key,
                  ),
              )
              .map(([key, value]) => (
                <span key={key}>
                  {key.replaceAll("_", " ")}: {displayModelValue(value)}
                </span>
              ))}
          </div>
          <div className="max-h-60 overflow-auto border">
            <table className="w-full text-left text-xs">
              <thead className="sticky top-0 bg-background">
                <tr className="border-b">
                  {predictionColumns.map((column) => (
                    <th key={column} className="px-2 py-1 font-medium">
                      {column}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {result.predictions.map((prediction, index) => (
                  <tr key={index} className="border-b align-top">
                    {predictionColumns.map((column) => (
                      <td
                        key={column}
                        className="whitespace-pre-wrap px-2 py-1"
                      >
                        {extractor && column === "content"
                          ? displayExtractionValue(prediction[column])
                          : displayModelValue(prediction[column])}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ) : null}
    </>
  );
}
