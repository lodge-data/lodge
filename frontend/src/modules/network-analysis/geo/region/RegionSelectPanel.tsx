/**
 * Result panel for a region select.
 *
 * The count alone is not usable, so the panel carries three more things: the
 * per-type breakdown that tells the analyst what they actually caught, an
 * explicit statement when a cap clipped the answer, and the actions that turn
 * the returned ids into work, select them in the pane or hand them to a
 * caller that filters the view down to them.
 *
 * Truncation is stated, never implied. "100,000 entities" that is silently the
 * first hundred thousand of a larger set is a wrong answer to a drawn region.
 *
 * The third action is a different question about the same ring: clipping a
 * DataTable's geometry rows to it (``SpatialClipForm``). It writes, so it is
 * offered only to a role that may write, and it is offered even when the
 * region caught no entities -- a region with nothing on the map in it can
 * still cross half a table's footprints.
 */

import { IconAlertTriangle, IconX } from "@tabler/icons-react";
import { useContext, useEffect, useMemo, useState } from "react";
import { Button } from "@/components/ui/button";
import { formatNumber } from "@/lib/format";
import { ProjectBranchContext } from "@/modules/branches/ProjectBranchContext";
import { SpatialClipForm } from "./SpatialClipForm";
import type { RegionSelection } from "./useRegionSelect";
import {
  cancelSpaceTimeSearch,
  getSpaceTimeSearch,
  searchSpaceTime,
  type SpaceTimeResult,
  type SpaceTimeSearchResponse,
} from "./spaceTimeSearchApi";
import { defineSourceText, useI18n } from "@/lib/i18n";

interface RegionSelectPanelProps {
  selection: RegionSelection | null;
  pending: boolean;
  error: string | null;
  onClear: () => void;
  /** Re-applies the ids as the pane's selection. */
  onSelectEntities?: (entityIds: string[]) => void;
  /** Narrows the pane to just these entities. */
  onIsolateEntities?: (entityIds: string[]) => void;
  /** Entity-type display names, when the pane has them. */
  typeLabels?: Record<string, string>;
  timeWindow?: { startEpochSeconds: number; endEpochSeconds: number };
  onSelectSpaceTimeResult?: (result: SpaceTimeResult) => void;
  /** Durable run restored from this pane's workspace snapshot. */
  initialSpaceTimeRunId?: string | null;
  savedZoneName?: string | null;
  /** Saves a newly-created run by reference in the pane snapshot. */
  onSpaceTimeRunChange?: (runId: string) => void;
}

export function RegionSelectPanel({
  selection,
  pending,
  error,
  onClear,
  onSelectEntities,
  onIsolateEntities,
  typeLabels,
  timeWindow,
  onSelectSpaceTimeResult,
  initialSpaceTimeRunId,
  savedZoneName,
  onSpaceTimeRunChange,
}: RegionSelectPanelProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const rows = useMemo(() => {
    if (!selection) return [];
    return Object.entries(selection.result.by_type).sort((a, b) => b[1] - a[1]);
  }, [selection]);
  const [clipOpen, setClipOpen] = useState(false);
  const [spaceTime, setSpaceTime] = useState<SpaceTimeSearchResponse | null>(
    null,
  );
  const [spaceTimeBusy, setSpaceTimeBusy] = useState(false);
  const [spaceTimeError, setSpaceTimeError] = useState<string | null>(null);
  const activeSearch =
    spaceTime?.status === "queued" || spaceTime?.status === "running";
  const activeRunId = activeSearch ? spaceTime?.run_id : undefined;
  useEffect(() => {
    if (!initialSpaceTimeRunId) return;
    let live = true;
    void getSpaceTimeSearch(initialSpaceTimeRunId)
      .then((answer) => {
        if (live) setSpaceTime(answer);
      })
      .catch((err) => {
        if (live) {
          setSpaceTimeError(
            err instanceof Error
              ? err.message
              : defineSourceText("Could not reopen the saved search"),
          );
        }
      });
    return () => {
      live = false;
    };
  }, [initialSpaceTimeRunId]);
  useEffect(() => {
    if (!activeRunId) return;
    const timer = window.setInterval(() => {
      void getSpaceTimeSearch(activeRunId)
        .then((answer) => {
          setSpaceTime(answer);
          if (answer.status === "failed")
            setSpaceTimeError(answer.error ?? defineSourceText("Search failed"));
        })
        .catch((err) =>
          setSpaceTimeError(
            err instanceof Error
              ? err.message
              : defineSourceText("Could not read search progress"),
          ),
        );
    }, 1_000);
    return () => window.clearInterval(timer);
  }, [activeRunId]);
  // The clip endpoint requires editor. Read through the context rather than
  // waiting for the server to refuse: an offered action that always fails is
  // worse than an absent one, and the refusal is a 404 that says nothing about
  // why. ``canManage`` on this context IS "editor or better on this project";
  // read as an optional context so the panel stays renderable on its own.
  const canClip = useContext(ProjectBranchContext)?.canManage ?? false;
  const restoringSavedSearch =
    Boolean(initialSpaceTimeRunId) &&
    spaceTime?.run_id !== initialSpaceTimeRunId &&
    spaceTimeError === null;

  if (pending) {
    return (
      <div
        className="w-full rounded-lg border bg-background/95 px-3 py-2 text-xs text-muted-foreground shadow-sm"
        data-testid="geo-region-panel-pending"
      >
        {i18nT("Selecting entities in the drawn region…")}
      </div>
    );
  }

  if (error) {
    return (
      <div
        className="flex w-full items-start gap-2 rounded-lg border bg-background/95 px-3 py-2 text-xs text-destructive shadow-sm"
        role="alert"
        data-testid="geo-region-panel-error"
      >
        <IconAlertTriangle size={14} className="mt-0.5 shrink-0" />
        <span className="flex-1">{error}</span>
        <button type="button" onClick={onClear} aria-label={i18nT("Dismiss")}>
          <IconX size={12} />
        </button>
      </div>
    );
  }

  if (!selection && !initialSpaceTimeRunId) return null;

  const result = selection?.result ?? null;
  const zoneName =
    selection?.zoneName ?? savedZoneName ?? "Saved space-time search";
  const runSpaceTimeSearch = async () => {
    if (!timeWindow || !selection) return;
    setSpaceTimeBusy(true);
    setSpaceTimeError(null);
    try {
      const answer = await searchSpaceTime({
        projectId: selection.projectId,
        polygon: selection.polygon,
        startEpochSeconds: timeWindow.startEpochSeconds,
        endEpochSeconds: timeWindow.endEpochSeconds,
      });
      setSpaceTime(answer);
      onSpaceTimeRunChange?.(answer.run_id);
    } catch (err) {
      setSpaceTimeError(
        err instanceof Error ? err.message : defineSourceText("Space-time search failed"),
      );
    } finally {
      setSpaceTimeBusy(false);
    }
  };
  const cancelActiveSearch = async () => {
    if (!spaceTime) return;
    setSpaceTimeError(null);
    try {
      setSpaceTime(await cancelSpaceTimeSearch(spaceTime.run_id));
    } catch (err) {
      setSpaceTimeError(
        err instanceof Error ? err.message : defineSourceText("Could not cancel search"),
      );
    }
  };
  return (
    <div
      className="flex w-full flex-col rounded-lg border bg-background/95 shadow-sm"
      data-testid="geo-region-panel"
    >
      <div className="flex items-center gap-2 border-b px-3 py-2">
        <div className="min-w-0 flex-1">
          <div className="truncate text-xs font-medium" title={zoneName}>
            {zoneName}
          </div>
          <div
            className="text-caption text-muted-foreground"
            data-testid="geo-region-count"
          >
            {result
              ? i18nT(
                  "{count, plural, one {# entity in region} other {# entities in region}}",
                  { count: result.count },
                )
              : i18nT("Saved space-time search")}
          </div>
        </div>
        <button
          type="button"
          onClick={onClear}
          className="rounded p-1 text-muted-foreground hover:bg-surface-hover"
          aria-label={i18nT("Clear region selection")}
          data-testid="geo-region-clear"
        >
          <IconX size={12} />
        </button>
      </div>

      {result?.truncated ? (
        <div
          className="flex items-start gap-2 border-b bg-amber-500/10 px-3 py-2 text-caption text-amber-700 dark:text-amber-400"
          role="status"
          data-testid="geo-region-truncated"
        >
          <IconAlertTriangle size={13} className="mt-0.5 shrink-0" />
          {i18nRich(
            "<tag0> More entities fall in this region than can be returned at once ( {value0} examined, caps {value1} candidates / {value2} results). Draw a smaller region for a complete answer.</tag0>",
            {
              value0: formatNumber(result.candidate_count),
              value1: formatNumber(result.candidate_cap),
              value2: formatNumber(result.result_cap),
              tag0: (chunks) => <span>{chunks}</span>,
            },
          )}
        </div>
      ) : null}

      {result?.polygon_repaired ? (
        <div
          className="border-b px-3 py-1.5 text-caption text-muted-foreground"
          data-testid="geo-region-repaired"
        >
          {i18nT(
            "The drawn outline crossed itself and was repaired before the region was tested.",
          )}
        </div>
      ) : null}

      {result && rows.length > 0 ? (
        <ul
          className="max-h-48 divide-y overflow-y-auto"
          data-testid="geo-region-by-type"
        >
          {rows.map(([type, count]) => (
            <li
              key={type}
              className="flex items-center gap-2 px-3 py-1.5 text-caption"
            >
              <span className="min-w-0 flex-1 truncate" title={type}>
                {typeLabels?.[type] ?? type}
              </span>
              <span className="tabular-nums text-muted-foreground">
                {formatNumber(count)}
              </span>
            </li>
          ))}
        </ul>
      ) : result ? (
        <div className="px-3 py-2 text-caption text-muted-foreground">
          {i18nT("No entities fall inside this region.")}
        </div>
      ) : null}

      {result &&
      ((result.count > 0 && (onSelectEntities || onIsolateEntities)) ||
        canClip ||
        timeWindow) ? (
        <div className="flex flex-wrap items-center gap-1 border-t p-2">
          {result.count > 0 && onSelectEntities ? (
            <Button
              variant="ghost"
              size="sm"
              className="min-w-[7rem] flex-1 text-xs"
              onClick={() => onSelectEntities(result.entity_ids)}
              data-testid="geo-region-select-entities"
            >
              {i18nT("Select in pane")}
            </Button>
          ) : null}
          {result.count > 0 && onIsolateEntities ? (
            <Button
              variant="ghost"
              size="sm"
              className="min-w-[7rem] flex-1 text-xs"
              onClick={() => onIsolateEntities(result.entity_ids)}
              data-testid="geo-region-isolate-entities"
            >
              {i18nT("Show only these")}
            </Button>
          ) : null}
          {/* Offered whatever the entity count is: a region holding no
           *  entities can still hold rows of a geometry table. */}
          {canClip ? (
            <Button
              variant="ghost"
              size="sm"
              className="min-w-[7rem] flex-1 text-xs"
              onClick={() => setClipOpen((open) => !open)}
              aria-expanded={clipOpen}
              data-testid="geo-region-clip-toggle"
            >
              {clipOpen ? i18nT("Cancel clip") : i18nT("Clip a table")}
            </Button>
          ) : null}
          {timeWindow ? (
            <>
              <Button
                variant="ghost"
                size="sm"
                className="min-w-[7rem] flex-1 text-xs"
                disabled={spaceTimeBusy || activeSearch}
                onClick={() => void runSpaceTimeSearch()}
              >
                {spaceTimeBusy || activeSearch
                  ? i18nT("Searching…")
                  : i18nT("Search time window")}
              </Button>
              {activeSearch && spaceTime ? (
                <Button
                  variant="ghost"
                  size="sm"
                  className="text-xs"
                  onClick={() => void cancelActiveSearch()}
                >
                  {i18nT("Cancel")}
                </Button>
              ) : null}
            </>
          ) : null}
        </div>
      ) : null}

      {spaceTimeError ? (
        <div className="border-t px-3 py-2 text-caption text-destructive">
          {spaceTimeError}
        </div>
      ) : null}
      {spaceTime ? (
        <div className="border-t">
          <div className="px-3 py-1.5 text-caption text-muted-foreground">
            {activeSearch
              ? i18nT("{value0} of {value1} tracked objects checked", {
                  value0: spaceTime.progress.completed ?? 0,
                  value1: spaceTime.progress.total ?? spaceTime.searched,
                })
              : spaceTime.status === "cancelled"
                ? i18nT("Search cancelled; no partial result was saved")
                : i18nT(
                    "{value0} of {value1} tracked objects met this region",
                    { value0: spaceTime.count, value1: spaceTime.searched },
                  )}
            {initialSpaceTimeRunId === spaceTime.run_id
              ? i18nT("· Saved with workspace")
              : null}
          </div>
          {spaceTime.results.length ? (
            <div className="max-h-36 overflow-y-auto">
              {spaceTime.results.map((row) => (
                <button
                  key={row.entity_id}
                  type="button"
                  className="flex w-full items-center justify-between gap-2 border-t px-3 py-1.5 text-left text-caption hover:bg-surface-hover"
                  onClick={() => {
                    if (onSelectSpaceTimeResult) onSelectSpaceTimeResult(row);
                    else onSelectEntities?.([row.entity_id]);
                  }}
                >
                  <span className="truncate">
                    {row.entity_name ?? row.entity_id}
                  </span>
                  <span className="shrink-0 text-muted-foreground">
                    {row.intervals.length}{" "}
                    {row.intervals.length === 1
                      ? i18nT("visit")
                      : i18nT("visits")}
                  </span>
                </button>
              ))}
            </div>
          ) : null}
        </div>
      ) : restoringSavedSearch ? (
        <div className="border-t px-3 py-2 text-caption text-muted-foreground">
          {i18nT("Reopening saved search…")}
        </div>
      ) : null}

      {canClip && clipOpen && selection ? (
        <SpatialClipForm
          projectId={selection.projectId}
          polygon={selection.polygon}
          zoneName={zoneName}
        />
      ) : null}
    </div>
  );
}
