import { useEffect, useState } from "react";
import { defineSourceText as i18nT } from "@/lib/i18n";
import { Button } from "@/components/ui/button";
import {
  accessRequest,
  messageOf,
  type AccessContext,
  type SavedRule,
} from "./api";
import { running, useAccessJob } from "./jobState";
import { ProgressBar, StatusPill } from "./jobDisplay";
import { Field, fieldClass } from "@/components/ui/field";
import { Pill } from "@/components/ui/pill";
import { ErrorNote, Section } from "@/components/ui/section";

interface TableSource {
  id: string;
  name: string;
  live_transaction_id: string | null;
  branch_name: string | null;
}

export function TableInputReview({
  context,
  rule,
  editable,
}: {
  context: AccessContext;
  rule: SavedRule;
  editable: boolean;
}) {
  const [sources, setSources] = useState<TableSource[]>([]);
  const [selected, setSelected] = useState("");
  const [jobId, setJobId] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const { job, error: jobError } = useAccessJob(context, jobId, refresh);
  const completed = job?.status === "succeeded" ? job.id : null;
  useEffect(() => {
    let live = true;
    void accessRequest<{ sources: TableSource[] }>(
      context,
      `/rules/${rule.id}/table-input-sources`,
    )
      .then((data) => {
        if (live) {
          setSources(data.sources);
          setSelected((value) =>
            data.sources.some((source) => source.id === value)
              ? value
              : (data.sources[0]?.id ?? ""),
          );
        }
      })
      .catch((e) => {
        if (live) setError(messageOf(e));
      });
    return () => {
      live = false;
    };
  }, [context, rule.id, rule.version, completed]);
  const act = async (path: string, body?: unknown) => {
    setBusy(true);
    setError("");
    try {
      const result = await accessRequest<{ job_id?: string }>(
        context,
        path,
        "POST",
        body,
      );
      if (result.job_id) setJobId(result.job_id);
      setRefresh((value) => value + 1);
    } catch (e) {
      setError(messageOf(e));
    } finally {
      setBusy(false);
    }
  };
  const source = sources.find((value) => value.id === selected);
  return (
    <Section
      title={i18nT("Table data that decides access")}
      description={i18nT(
        "Approval checks this rule against the rows of one table. Choose the table and review it.",
      )}
      actions={<Pill>{sources.length}</Pill>}
    >
      <div className="grid gap-3">
        <ErrorNote>{error || jobError}</ErrorNote>
        <div className="flex min-w-0 flex-wrap items-end gap-2">
          <Field label={i18nT("Table")} className="min-w-0 flex-1">
            <select
              className={fieldClass}
              aria-label={i18nT("Table data to review")}
              value={selected}
              onChange={(event) => setSelected(event.target.value)}
            >
              {!sources.length && (
                <option value="">{i18nT("No readable table data")}</option>
              )}
              {sources.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name} · {item.branch_name ?? i18nT("Main")}
                </option>
              ))}
            </select>
          </Field>
          {editable && (
            <Button
              size="sm"
              type="button"
              disabled={busy || !source || !rule.enabled || running(job)}
              onClick={() =>
                void act(`/rules/${rule.id}/inputs`, {
                  source_kind: "table_rows",
                  expected_version: rule.version,
                  table_id: source?.id,
                  expected_transaction_id: source?.live_transaction_id ?? null,
                })
              }
            >
              {i18nT("Review table data")}
            </Button>
          )}
        </div>
        {!sources.length && (
          <p className="text-center text-xs text-muted-foreground">
            {i18nT("No tables are available to review yet.")}
          </p>
        )}
        {job && (
          <div className="grid gap-1.5 rounded-lg bg-muted/40 p-3">
            <div className="flex flex-wrap items-center gap-2">
              <StatusPill status={job.status} />
              <span className="text-xs text-muted-foreground tabular-nums">
                {job.processed} {i18nT("processed")}
              </span>
              <span className="flex-1" />
              {editable && running(job) && (
                <Button
                  size="sm"
                  variant="ghost"
                  type="button"
                  disabled={busy || job.status === "cancelling"}
                  onClick={() => void act(`/jobs/${job.id}/cancel`)}
                >
                  {i18nT("Cancel")}
                </Button>
              )}
              {editable && ["failed", "cancelled"].includes(job.status) && (
                <Button
                  size="sm"
                  variant="outline"
                  type="button"
                  disabled={busy}
                  onClick={() => void act(`/jobs/${job.id}/retry`)}
                >
                  {i18nT("Retry")}
                </Button>
              )}
            </div>
            <ProgressBar
              processed={job.processed}
              total={job.total}
              status={job.status}
            />
            {job.error && (
              <p role="alert" className="text-xs text-destructive">
                {job.error}
              </p>
            )}
          </div>
        )}
      </div>
    </Section>
  );
}
