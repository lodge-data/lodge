import {
  IconAlertTriangle,
  IconChevronDown,
  IconFingerprint,
} from "@tabler/icons-react";
import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { cn } from "@/lib/utils";
import { fetchValueProvenance } from "@/modules/lineage/valueSource/valueSourceApi";
import { provenanceSourceHref } from "@/modules/lineage/valueSource/valueSourceModel";
import { DocumentQuoteCitation } from "@/modules/lineage/valueSource/DocumentQuoteCitation";
import type {
  PropertyProvenanceRecord,
  PropertyProvenanceResponse,
  PropertyProvenanceSummary,
} from "./types";
import { defineSourceText, getActiveLocale, useI18n } from "@/lib/i18n";

interface PropertyProvenanceButtonProps {
  projectId?: string | null;
  entityId: string;
  propertyName: string;
  summary?: PropertyProvenanceSummary | null;
}

export function PropertyProvenanceButton({
  projectId,
  entityId,
  propertyName,
  summary,
}: PropertyProvenanceButtonProps) {
  const { t: i18nT } = useI18n();
  const [open, setOpen] = useState(false);
  const evidence = usePropertyProvenance(entityId, propertyName);

  const evidenceCount = summary?.evidence_count ?? 0;
  const hasEvidence = evidenceCount > 0;

  async function toggle() {
    const next = !open;
    setOpen(next);
    if (next) await evidence.load();
  }

  return (
    <div className="mt-1.5">
      <button
        type="button"
        onClick={toggle}
        className={cn(
          "inline-flex items-center gap-1 rounded border px-2 py-0.5 text-caption font-medium",
          hasEvidence
            ? "selection-glass text-foreground hover:bg-surface-hover"
            : "border-border text-muted-foreground hover:bg-muted",
        )}
        aria-expanded={open}
      >
        {summary?.has_conflict ? (
          <IconAlertTriangle className="h-3 w-3" aria-hidden />
        ) : (
          <IconFingerprint className="h-3 w-3" aria-hidden />
        )}
        <span>{i18nT("Why")}</span>
        {hasEvidence ? <span>{evidenceCount}</span> : null}
        <IconChevronDown
          className={cn("h-3 w-3 transition-transform", open && "rotate-180")}
          aria-hidden
        />
      </button>

      {open ? (
        <div className="border-border bg-muted/25 mt-2 rounded border p-2 text-xs">
          <ProvenanceEvidence evidence={evidence} projectId={projectId} />
        </div>
      ) : null}
    </div>
  );
}

/** The evidence behind one property, loaded as soon as it mounts: the
 *  inline form of the "Why" button for surfaces that open it on demand. */
export function PropertyProvenancePanel({
  projectId,
  entityId,
  propertyName,
}: {
  projectId?: string | null;
  entityId: string;
  propertyName: string;
}) {
  const evidence = usePropertyProvenance(entityId, propertyName);
  const { load } = evidence;
  useEffect(() => {
    void load();
  }, [load]);
  return <ProvenanceEvidence evidence={evidence} projectId={projectId} />;
}

type PropertyProvenanceState = ReturnType<typeof usePropertyProvenance>;

function usePropertyProvenance(entityId: string, propertyName: string) {
  const [busy, setBusy] = useState(false);
  const [loadingPage, setLoadingPage] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [data, setData] = useState<PropertyProvenanceResponse | null>(null);
  const [firstPage, setFirstPage] = useState<PropertyProvenanceResponse | null>(
    null,
  );
  const [pageCursors, setPageCursors] = useState<(string | null)[]>([]);
  const [pageIndex, setPageIndex] = useState(0);

  const fetchPage = useCallback(
    (cursor: string | null) =>
      fetchValueProvenance({ entityId, property: propertyName }, cursor),
    [entityId, propertyName],
  );

  const load = useCallback(async () => {
    if (data || busy) return;
    setBusy(true);
    setError(null);
    try {
      const payload = await fetchPage(null);
      setData(payload);
      setFirstPage(payload);
      setPageCursors([null]);
      setPageIndex(0);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : defineSourceText("Failed to load"),
      );
    } finally {
      setBusy(false);
    }
  }, [data, busy, fetchPage]);

  async function nextPage() {
    if (
      !data ||
      loadingPage ||
      !data.pagination.has_more ||
      !data.pagination.next_cursor
    )
      return;
    const nextCursor = data.pagination.next_cursor;
    setLoadingPage(true);
    setError(null);
    try {
      const payload = await fetchPage(nextCursor);
      setData(payload);
      setPageCursors((current) => [
        ...current.slice(0, pageIndex + 1),
        nextCursor,
      ]);
      setPageIndex((current) => current + 1);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : defineSourceText("Failed to load"),
      );
    } finally {
      setLoadingPage(false);
    }
  }

  async function previousPage() {
    if (!data || loadingPage || pageIndex === 0) return;
    const previousIndex = pageIndex - 1;
    const previousCursor = pageCursors[previousIndex];
    if (previousCursor === undefined) return;
    setLoadingPage(true);
    setError(null);
    try {
      const payload =
        previousCursor === null && firstPage
          ? firstPage
          : await fetchPage(previousCursor);
      setData(payload);
      setPageIndex(previousIndex);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : defineSourceText("Failed to load"),
      );
    } finally {
      setLoadingPage(false);
    }
  }

  return {
    busy,
    loadingPage,
    error,
    data,
    firstPage,
    pageIndex,
    load,
    nextPage,
    previousPage,
  };
}

function ProvenanceEvidence({
  evidence,
  projectId,
}: {
  evidence: PropertyProvenanceState;
  projectId?: string | null;
}) {
  const { t: i18nT } = useI18n();
  const { busy, error, data, firstPage } = evidence;
  return (
    <>
      {busy ? (
        <p className="text-muted-foreground">{i18nT("Loading...")}</p>
      ) : null}
      {error ? <p className="text-destructive">{error}</p> : null}
      {!busy && data ? (
        <ProvenanceRows
          data={data}
          snapshotSummary={firstPage?.summary ?? data.summary}
          snapshotTotal={firstPage?.pagination.total ?? data.pagination.total}
          projectId={projectId}
          loadingPage={evidence.loadingPage}
          pageIndex={evidence.pageIndex}
          onNextPage={evidence.nextPage}
          onPreviousPage={evidence.previousPage}
        />
      ) : null}
    </>
  );
}

function ProvenanceRows({
  data,
  snapshotSummary,
  snapshotTotal,
  projectId,
  loadingPage,
  pageIndex,
  onNextPage,
  onPreviousPage,
}: {
  data: PropertyProvenanceResponse;
  snapshotSummary?: PropertyProvenanceSummary;
  snapshotTotal?: number;
  projectId?: string | null;
  loadingPage: boolean;
  pageIndex: number;
  onNextPage: () => void;
  onPreviousPage: () => void;
}) {
  const { t: i18nT } = useI18n();
  if (data.records.length === 0 && pageIndex === 0) {
    return (
      <p className="text-muted-foreground">{i18nT("No evidence recorded.")}</p>
    );
  }
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2 text-caption">
        <span className="text-muted-foreground">
          {snapshotTotal === undefined
            ? i18nT("Sources")
            : i18nT("{count, plural, one {# source} other {# sources}}", {
                count: snapshotTotal,
              })}
        </span>
        {snapshotSummary?.has_conflict ? (
          <span className="text-amber-700">{i18nT("conflict")}</span>
        ) : null}
        {(snapshotSummary?.source_kinds ?? []).map((kind) => (
          <span
            key={kind}
            className="bg-background text-muted-foreground rounded px-1.5 py-0.5"
          >
            {kind}
          </span>
        ))}
      </div>
      <ol
        className="max-h-80 space-y-1.5 overflow-y-auto pr-1"
        aria-busy={loadingPage}
      >
        {data.records.map((record) => {
          const manualActor =
            record.emitter.kind === "manual_entity_profile_edit" &&
            typeof record.emitter.actor_email === "string"
              ? record.emitter.actor_email
              : null;
          const label = provenanceLabel(record, manualActor, i18nT);
          const href = provenanceSourceHref(projectId, record);
          return (
            <li
              key={record.id}
              className="bg-background/80 border-border/60 rounded border px-2 py-1.5"
            >
              <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                {href ? (
                  <Link
                    to={href}
                    className="text-primary font-medium underline-offset-2 hover:underline"
                    title={i18nT("Open source location")}
                  >
                    {label}
                  </Link>
                ) : (
                  <span className="font-medium">{label}</span>
                )}
                <span className="text-muted-foreground">
                  {record.value_type}
                </span>
                <span
                  className={cn(
                    "rounded px-1.5 py-0.5 text-caption",
                    record.status === "active"
                      ? "bg-emerald-50 text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-400"
                      : "bg-muted text-muted-foreground",
                  )}
                >
                  {record.status}
                </span>
              </div>
              {record.citation ? (
                <DocumentQuoteCitation citation={record.citation} href={href} />
              ) : null}
              {record.source_columns.length > 0 ? (
                <p className="text-muted-foreground mt-1">
                  {record.source_columns.join(", ")}
                </p>
              ) : null}
              {manualActor ? (
                <p className="mt-1 text-caption text-muted-foreground">
                  {i18nT("Recorded {value0} · {value1}", {
                    value0: new Date(record.created_at).toLocaleString(
                      getActiveLocale(),
                    ),
                    value1:
                      record.review_status === "manual_asserted" ||
                      !record.review_status
                        ? i18nT("Manual asserted")
                        : record.review_status.replace(/_/g, " "),
                  })}
                </p>
              ) : null}
              <p className="text-muted-foreground mt-1 font-mono text-caption">
                {record.value_fingerprint.slice(0, 16)}
              </p>
            </li>
          );
        })}
      </ol>
      {pageIndex > 0 || data.pagination.has_more ? (
        <nav
          className="flex items-center justify-between gap-2"
          aria-label={i18nT("Evidence")}
        >
          <button
            type="button"
            onClick={onPreviousPage}
            disabled={loadingPage || pageIndex === 0}
            className="text-primary text-caption underline-offset-2 hover:underline disabled:opacity-50"
          >
            {i18nT("Previous")}
          </button>
          <span
            className="text-muted-foreground text-caption"
            aria-live="polite"
          >
            {loadingPage
              ? i18nT("Loading...")
              : i18nT("Page {value0}", { value0: pageIndex + 1 })}
          </span>
          <button
            type="button"
            onClick={onNextPage}
            disabled={
              loadingPage ||
              !data.pagination.has_more ||
              !data.pagination.next_cursor
            }
            className="text-primary text-caption underline-offset-2 hover:underline disabled:opacity-50"
          >
            {i18nT("Next")}
          </button>
        </nav>
      ) : null}
    </div>
  );
}

/** Who or what a provenance record names as the value's origin. A person's
 *  edit backed by a source other than the record itself (a document passage)
 *  says so. */
function provenanceLabel(
  record: PropertyProvenanceRecord,
  manualActor: string | null,
  i18nT: ReturnType<typeof useI18n>["t"],
): string {
  if (!manualActor) return record.source.breadcrumb ?? record.source.kind;
  if (record.source.kind === "document")
    return i18nT("Asserted from a document by {value0}", { value0: manualActor });
  if (record.source.kind !== "entity")
    return i18nT("Asserted from a source by {value0}", { value0: manualActor });
  return i18nT("Manual edit by {value0}", { value0: manualActor });
}
