import { useCallback, useEffect, useMemo, useState } from "react";
import {
  IconCheck,
  IconFileSearch,
  IconLoader2,
  IconX,
} from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import { formatDateTime } from "@/lib/format";
import { useI18n } from "@/lib/i18n";

import {
  CompactSelect,
  ExtractionReviewModeSelect,
} from "./ExtractionReviewControls";
import { ExtractionReviewDetail } from "./ExtractionReviewDetail";
import {
  STATUS_OPTIONS,
  fetchExtractionReviews,
  reviewStatusTone,
  type StatusFilter,
  type ExtractionReviewMode,
  type ExtractionReviewSummary,
} from "./extractionReviewApi";
import {
  DataTable,
  EmptyState,
  ErrorNote,
  SectionShell,
  StatusChip,
  ToolbarSpacer,
  type Column,
} from "./ui";
import { useBulkReviewDecisions } from "./useBulkReviewDecisions";

const PAGE_SIZE = 50;

function humanize(value: string): string {
  return value.replace(/_/g, " ");
}

/**
 * Document extractions held for review. The queue lists held documents; a
 * document opens into its entities and relations with their cited quotes.
 * Many documents can be accepted or rejected at once.
 */
export function ExtractionReviewTab({
  projectId,
  refreshToken,
  onChanged,
}: {
  projectId: string;
  refreshToken: number;
  onChanged: () => void;
}) {
  const { t: i18nT } = useI18n();
  const [status, setStatus] = useState<StatusFilter>("pending");
  const [items, setItems] = useState<ExtractionReviewSummary[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [openId, setOpenId] = useState<string | null>(null);
  const [mode, setMode] = useState<ExtractionReviewMode | null>(null);

  const load = useCallback(
    async (offset: number, signal?: AbortSignal) => {
      setLoading(true);
      setError(null);
      try {
        const page = await fetchExtractionReviews(projectId, {
          status,
          offset,
          limit: PAGE_SIZE,
          signal,
        });
        setItems((current) =>
          offset === 0 ? page.items : [...current, ...page.items],
        );
        setTotal(page.total);
      } catch (cause) {
        if (signal?.aborted) return;
        setError(
          cause instanceof Error
            ? cause.message
            : i18nT("Failed to load extractions"),
        );
      } finally {
        if (!signal?.aborted) setLoading(false);
      }
    },
    [i18nT, projectId, status],
  );

  useEffect(() => {
    const controller = new AbortController();
    setSelected(new Set());
    void load(0, controller.signal);
    return () => controller.abort();
  }, [load, refreshToken]);

  const afterBulk = useCallback(() => {
    setSelected(new Set());
    void load(0);
    onChanged();
  }, [load, onChanged]);
  const bulk = useBulkReviewDecisions(projectId, afterBulk);

  const pendingIds = useMemo(
    () =>
      items.filter((item) => item.status === "pending").map((item) => item.id),
    [items],
  );
  const openIndex = openId ? items.findIndex((item) => item.id === openId) : -1;

  const afterDecision = useCallback(() => {
    // Move straight to the next pending document so a queue clears quickly.
    const after = items
      .slice(openIndex + 1)
      .find((item) => item.status === "pending");
    const before = items
      .slice(0, Math.max(openIndex, 0))
      .find((item) => item.status === "pending");
    setOpenId(after?.id ?? before?.id ?? null);
    void load(0);
    onChanged();
  }, [items, load, onChanged, openIndex]);

  const toggleSelected = (id: string, checked: boolean) =>
    setSelected((current) => {
      const next = new Set(current);
      if (checked) next.add(id);
      else next.delete(id);
      return next;
    });
  const allPendingSelected =
    pendingIds.length > 0 && pendingIds.every((id) => selected.has(id));

  const columns: Array<Column<ExtractionReviewSummary>> = [
    {
      key: "select",
      header: (
        <input
          type="checkbox"
          className="h-3.5 w-3.5 accent-foreground"
          aria-label={i18nT("Select every pending document shown")}
          checked={allPendingSelected}
          disabled={pendingIds.length === 0 || bulk.progress !== null}
          onChange={(event) =>
            setSelected(event.target.checked ? new Set(pendingIds) : new Set())
          }
        />
      ),
      className: "w-8",
      render: (item) => (
        <input
          type="checkbox"
          className="h-3.5 w-3.5 accent-foreground"
          aria-label={i18nT("Select {value0}", { value0: item.document_name })}
          checked={selected.has(item.id)}
          disabled={item.status !== "pending" || bulk.progress !== null}
          onClick={(event) => event.stopPropagation()}
          onChange={(event) => toggleSelected(item.id, event.target.checked)}
        />
      ),
    },
    {
      key: "document",
      header: i18nT("Document"),
      className: "min-w-0",
      render: (item) => (
        <button
          type="button"
          className="text-left font-medium [overflow-wrap:anywhere] hover:underline"
          onClick={(event) => {
            event.stopPropagation();
            setOpenId(item.id);
          }}
        >
          {item.document_name || i18nT("Untitled document")}
        </button>
      ),
    },
    {
      key: "entities",
      header: i18nT("Items"),
      className: "w-20 text-right tabular-nums",
      render: (item) => item.records_count.toLocaleString(),
    },
    {
      key: "relations",
      header: i18nT("Relations"),
      className: "w-20 text-right tabular-nums",
      render: (item) => item.relations_count.toLocaleString(),
    },
    {
      key: "extracted",
      header: i18nT("From files"),
      className: "whitespace-nowrap text-muted-foreground tabular-nums",
      render: (item) => formatDateTime(item.extracted_at),
    },
    {
      key: "status",
      header: i18nT("Status"),
      render: (item) => (
        <StatusChip tone={reviewStatusTone(item.status)}>
          {humanize(item.status)}
        </StatusChip>
      ),
    },
  ];

  const toolbar = (
    <>
      <CompactSelect
        ariaLabel={i18nT("Review status")}
        value={status}
        options={STATUS_OPTIONS}
        onChange={(value) => {
          setOpenId(null);
          setStatus(value);
        }}
      />
      <ExtractionReviewModeSelect projectId={projectId} onMode={setMode} />
      <ToolbarSpacer />
      {bulk.progress ? (
        <>
          <span className="flex items-center gap-1 text-[11px] tabular-nums text-muted-foreground">
            <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
            {bulk.progress.decision === "accept"
              ? i18nT("Accepting {value0} of {value1}", {
                  value0: bulk.progress.done,
                  value1: bulk.progress.total,
                })
              : i18nT("Rejecting {value0} of {value1}", {
                  value0: bulk.progress.done,
                  value1: bulk.progress.total,
                })}
          </span>
          <Button
            variant="ghost"
            size="sm"
            className="h-7 px-2 text-xs"
            onClick={bulk.stop}
          >
            {i18nT("Stop")}
          </Button>
        </>
      ) : selected.size > 0 ? (
        <>
          <span className="text-[11px] tabular-nums text-muted-foreground">
            {i18nT("{value0} selected", { value0: selected.size })}
          </span>
          <Button
            variant="outline"
            size="sm"
            className="h-7 gap-1 px-2 text-xs"
            onClick={() => void bulk.run("reject", [...selected])}
          >
            <IconX className="h-3.5 w-3.5" />
            {i18nT("Reject selected")}
          </Button>
          <Button
            size="sm"
            className="h-7 gap-1 px-2 text-xs"
            onClick={() => void bulk.run("accept", [...selected])}
          >
            <IconCheck className="h-3.5 w-3.5" />
            {i18nT("Accept selected")}
          </Button>
        </>
      ) : (
        <span className="text-[11px] tabular-nums text-muted-foreground">
          {i18nT("{count, plural, one {# document} other {# documents}}", { count: total })}
        </span>
      )}
    </>
  );

  return (
    <SectionShell
      toolbar={toolbar}
      inspector={
        openId ? (
          <ExtractionReviewDetail
            reviewId={openId}
            position={openIndex >= 0 ? { index: openIndex, total } : null}
            onPrevious={
              openIndex > 0 ? () => setOpenId(items[openIndex - 1].id) : null
            }
            onNext={
              openIndex >= 0 && openIndex + 1 < items.length
                ? () => setOpenId(items[openIndex + 1].id)
                : null
            }
            onClose={() => setOpenId(null)}
            onDecided={afterDecision}
          />
        ) : undefined
      }
    >
      {error ? <ErrorNote message={error} /> : null}
      <DataTable
        columns={columns}
        rows={items}
        rowKey={(item) => item.id}
        onRowClick={(item) => setOpenId(item.id)}
        selectedKey={openId}
        loading={loading}
        empty={
          <EmptyState
            icon={IconFileSearch}
            title={i18nT("No extractions to review")}
            hint={
              mode === "hold"
                ? i18nT(
                    "Documents extracted from now on wait here before reaching the graph.",
                  )
                : i18nT(
                    "Choose Hold extraction for review to check documents before they reach the graph.",
                  )
            }
          />
        }
      />
      {items.length < total ? (
        <div className="flex justify-center p-2">
          <Button
            variant="ghost"
            size="sm"
            className="h-7 text-xs"
            disabled={loading}
            onClick={() => void load(items.length)}
          >
            {i18nT("Show {value0} more", {
              value0: Math.min(PAGE_SIZE, total - items.length),
            })}
          </Button>
        </div>
      ) : null}
    </SectionShell>
  );
}
