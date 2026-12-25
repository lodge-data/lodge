import { useEffect, useState } from "react";
import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogTitle,
  DialogDescription,
  DialogTrigger,
} from "@/components/ui/dialog";
import { formatNumber, useI18n } from "@/lib/i18n";
import {
  cancelTabularMaterializationRun,
  getTabularMaterializationRun,
  isTabularRunActive,
  type TabularOntologyMapping,
  type TabularOntologyRun,
} from "./api";

import { SummaryRepairFields } from "./SummaryRepairFields";
import type { TimeSeriesShadow } from "./timeSeriesShadows";

type Preview = { token: string; relationships: number; bundles: number };

export function MappingRepairControl({
  mapping,
  onReload,
}: {
  mapping: TabularOntologyMapping;
  onReload: () => Promise<void>;
}) {
  const { locale, t } = useI18n();
  const [open, setOpen] = useState(false);
  const [kind, setKind] = useState("undated");
  const [summaries, setSummaries] = useState<Record<string, TimeSeriesShadow>>(
    {},
  );
  const [ordinals, setOrdinals] = useState<number[]>([]);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [run, setRun] = useState<TabularOntologyRun | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const relationships = (mapping.mapping_config.relationship_mappings ??
    []) as Array<{ relationship_type: string; valid_time_mode?: string }>;
  const active = !!run && isTabularRunActive(run.status);
  const repair = run?.execution_options.output_repair as
    { undo_root_id?: string; kind?: string } | undefined;
  const interrupted = !!run && ["failed", "cancelled"].includes(run.status);
  const path = `/ontology/tabular/mappings/${mapping.id}`;

  useEffect(() => {
    if (!open) return;
    let disposed = false;
    setBusy(true);
    setError(null);
    void apiFetch<TabularOntologyRun[]>(`${path}/runs`)
      .then((runs) => {
        if (!disposed) setRun(runs[0] ?? null);
      })
      .catch((cause: unknown) => {
        if (!disposed)
          setError(cause instanceof Error ? cause.message : String(cause));
      })
      .finally(() => {
        if (!disposed) setBusy(false);
      });
    return () => {
      disposed = true;
    };
  }, [open, path]);

  useEffect(() => {
    if (!open || !run || !isTabularRunActive(run.status)) return;
    let disposed = false;
    const timer = setTimeout(() => {
      void getTabularMaterializationRun(run.id)
        .then(async (next) => {
          if (disposed) return;
          setRun(next);
          if (!isTabularRunActive(next.status)) await onReload();
        })
        .catch((cause: unknown) => {
          if (!disposed) {
            setError(cause instanceof Error ? cause.message : String(cause));
            setRun({ ...run });
          }
        });
    }, 1500);
    return () => {
      disposed = true;
      clearTimeout(timer);
    };
  }, [open, run, onReload]);

  const perform = async (
    action: "preview" | "apply" | "resume" | "undo" | "cancel",
  ) => {
    setBusy(true);
    setError(null);
    try {
      if (action === "cancel" && run) {
        setRun(await cancelTabularMaterializationRun(run.id));
      } else if (action === "preview") {
        setPreview(
          await apiFetch<Preview>(`${path}/repair-preview`, {
            method: "POST",
            body: JSON.stringify({
              kind,
              ordinals: kind === "undated" ? ordinals : [],
              summaries: kind === "summaries" ? summaries : {},
            }),
          }),
        );
      } else {
        const body =
          action === "resume"
            ? { resume_run_id: run?.id }
            : action === "undo"
              ? { undo_run_id: run?.id }
              : {
                  kind,
                  ordinals: kind === "undated" ? ordinals : [],
                  summaries: kind === "summaries" ? summaries : {},
                  preview_token: preview?.token,
                };
        setRun(
          await apiFetch<TabularOntologyRun>(`${path}/repair-runs`, {
            method: "POST",
            body: JSON.stringify(body),
          }),
        );
        setPreview(null);
      }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
      if (action === "apply") setPreview(null);
    } finally {
      setBusy(false);
    }
  };

  if (mapping.status !== "active") return null;
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button variant="ghost" size="xs">
          {t("Repair existing outputs")}
        </Button>
      </DialogTrigger>
      <DialogContent className="max-w-xl">
        <DialogTitle>{t("Repair existing outputs")}</DialogTitle>
        <DialogDescription>{mapping.name}</DialogDescription>
        <p className="text-xs text-muted-foreground">
          {t(
            "Keep existing entities, properties, evidence, and resolution decisions.",
          )}
        </p>
        {error && (
          <p role="alert" className="text-sm text-destructive">
            {error}
          </p>
        )}
        {run &&
        (repair ||
          active ||
          run.execution_options.cache_repair_parent_run_id) ? (
          <div className="space-y-2 border-y py-2 text-sm" aria-live="polite">
            <p>
              {t("Status")}: {run.status}{" "}
              {active &&
                `${run.rows_processed ?? 0} / ${run.rows_total ?? "…"}`}
            </p>
            {run.error && (
              <p role="alert" className="text-destructive">
                {run.error}
              </p>
            )}
            <div className="flex gap-2">
              {active && (
                <Button
                  size="sm"
                  variant="outline"
                  disabled={busy || !!run.cancel_requested_at}
                  onClick={() => void perform("cancel")}
                >
                  {run.cancel_requested_at ? t("Stopping…") : t("Cancel")}
                </Button>
              )}
              {interrupted && repair && (
                <Button
                  size="sm"
                  disabled={busy}
                  onClick={() => void perform("resume")}
                >
                  {t("Resume repair")}
                </Button>
              )}
              {!active && repair && !repair.undo_root_id && (
                <Button
                  size="sm"
                  variant="outline"
                  disabled={busy}
                  onClick={() => void perform("undo")}
                >
                  {repair.kind === "summaries"
                    ? t("Restore previous summaries")
                    : t("Restore previous dates")}
                </Button>
              )}
            </div>
          </div>
        ) : null}
        {!active && !(interrupted && repair) && (
          <>
            <label className="space-y-1 text-sm">
              {t("Repair")}
              <select
                aria-label={t("Repair type")}
                value={kind}
                className="h-8 w-full rounded border bg-background px-2"
                disabled={busy}
                onChange={(event) => {
                  setKind(event.target.value);
                  setPreview(null);
                }}
              >
                <option value="undated">
                  {t("Remove unsupported relationship dates")}
                </option>
                <option value="summaries">
                  {t("Change profile summaries")}
                </option>
                <option value="cache">{t("Repair fast reads")}</option>
              </select>
            </label>
            {kind === "summaries" ? (
              <SummaryRepairFields
                mapping={mapping}
                values={summaries}
                disabled={busy}
                onChange={(values) => {
                  setSummaries(values);
                  setPreview(null);
                }}
              />
            ) : kind === "undated" ? (
              <>
                <p className="text-xs text-muted-foreground">
                  {t(
                    "Use when source update dates were mistaken for when a relationship held. Selected relationships become undated, including on future runs.",
                  )}
                </p>
                <fieldset className="max-h-56 overflow-y-auto divide-y">
                  <legend className="sr-only">
                    {t("Relationships to repair")}
                  </legend>
                  {relationships.map((rel, index) => (
                    <label
                      key={index}
                      className="flex min-w-0 items-center gap-2 py-2 text-sm"
                    >
                      <input
                        type="checkbox"
                        checked={ordinals.includes(index)}
                        disabled={busy}
                        onChange={(event) => {
                          setOrdinals(
                            event.target.checked
                              ? [...ordinals, index]
                              : ordinals.filter((i) => i !== index),
                          );
                          setPreview(null);
                        }}
                      />
                      <span className="break-words">
                        {rel.relationship_type.replace(/_/g, " ")}
                      </span>
                      {rel.valid_time_mode === "undated" && (
                        <span className="ml-auto text-xs text-muted-foreground">
                          {t("Undated")}
                        </span>
                      )}
                    </label>
                  ))}
                </fieldset>
              </>
            ) : (
              <p className="text-xs text-muted-foreground">
                {t(
                  "Fill missing cached values from the existing source. Entity extraction and resolution are preserved.",
                )}
              </p>
            )}
            {preview && (
              <p role="status" className="text-sm">
                {kind === "undated"
                  ? t(
                      "{count} relationships will have their dates cleared. Previous dates are saved for restoration.",
                      { count: formatNumber(preview.relationships, locale) },
                    )
                  : kind === "summaries"
                    ? t(
                        "{count} profiles will be checked and their selected summaries recomputed. Previous values are saved for restoration.",
                        { count: formatNumber(preview.bundles, locale) },
                      )
                    : t(
                        "Existing outputs can be reused. Only fast reads will be repaired.",
                      )}
              </p>
            )}
            <div className="flex justify-end gap-2">
              <Button
                variant="outline"
                disabled={
                  busy ||
                  (kind === "undated" && !ordinals.length) ||
                  (kind === "summaries" && !Object.keys(summaries).length)
                }
                onClick={() => void perform("preview")}
              >
                {t("Preview repair")}
              </Button>
              <Button
                disabled={busy || !preview}
                onClick={() => void perform("apply")}
              >
                {t("Apply repair")}
              </Button>
            </div>
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}
