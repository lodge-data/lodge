import { IconExternalLink } from "@tabler/icons-react";
import { useMemo, type ReactNode } from "react";
import { Skeleton } from "@/components/ui/skeleton";
import { useI18n } from "@/lib/i18n";
import { entityPagePath } from "@/modules/network-analysis/entityDetailPaths";
import { getAssetKindMeta } from "@/modules/workspace/assetKindMeta";
import { DocumentQuoteCitation } from "./DocumentQuoteCitation";
import { ListButton } from "./ListButton";
import { cellText, emptyValueText } from "./trailText";
import { useStepped } from "./useStepped";
import type { ValueRef } from "./valueMenuRequest";
import type { ValueRecord } from "./valueSourceApi";
import {
  contributingRecordIds,
  groupSourcesByAsset,
  groupSourcesByValue,
  valueAgreement,
  type ValueSource,
} from "./valueSourceModel";
import {
  useEntityRecord,
  useSourceRow,
  type Load,
  type ProvenancePages,
} from "./useValueSource";

export function PanelSkeleton({ rows = 3 }: { rows?: number }) {
  const { t } = useI18n();
  return (
    <div role="status" aria-label={t("Loading...")} className="space-y-1.5 px-3 py-2">
      {Array.from({ length: rows }, (_, index) => (
        <Skeleton key={index} className="h-7 w-full" />
      ))}
    </div>
  );
}

/** What a panel says when its read fails. A signed-out viewer is asked to
 *  sign in where there is a sign-in page (``signInHref``); a published app's
 *  viewer has none. ``onRetry`` offers to read again. */
export function PanelError({
  load,
  onRetry,
  signInHref = "/login",
}: {
  load: Extract<Load<unknown>, { status: "error" }>;
  onRetry?: () => void;
  signInHref?: string | null;
}) {
  const { t } = useI18n();
  if (load.signedOut && signInHref) {
    return (
      <p className="px-3 py-2 text-xs text-muted-foreground" role="alert">
        {t("Sign in to Lodge to see where this value came from.")}{" "}
        <a
          href={signInHref}
          target="_blank"
          rel="noopener noreferrer"
          className="text-primary underline-offset-2 hover:underline"
        >
          {t("Sign in")}
        </a>
      </p>
    );
  }
  return (
    <div role="alert">
      <p className="px-3 py-2 text-xs text-muted-foreground">{load.message}</p>
      {onRetry ? <ListButton onClick={onRetry}>{t("Try again")}</ListButton> : null}
    </div>
  );
}

function LinkRow({ href, title, detail }: { href: string | null; title: ReactNode; detail?: ReactNode }) {
  const body = (
    <>
      <span className="flex min-w-0 items-center gap-1.5">
        <span className="min-w-0 break-words text-xs font-medium text-foreground">{title}</span>
        {href ? <IconExternalLink size={12} aria-hidden className="shrink-0 text-muted-foreground" /> : null}
      </span>
      {detail ? <span className="block break-words text-caption text-muted-foreground">{detail}</span> : null}
    </>
  );
  return href ? (
    <a
      data-lodge-source-link
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      className="block px-3 py-1.5 hover:bg-surface-hover focus-visible:bg-accent focus-visible:outline-none"
    >
      {body}
    </a>
  ) : (
    <div className="px-3 py-1.5">{body}</div>
  );
}

/** One source: its asset, row number and the cells the value was read from. */
function SourceRow({ source, grouped = false }: { source: ValueSource; grouped?: boolean }) {
  const { t } = useI18n();
  const row = useSourceRow(source.id, source.kind === "datatable" ? source.rowKey : null);
  const name = source.name ?? t(getAssetKindMeta(source.kind).displayName);
  const located = row?.status === "ready" ? row.data : null;
  const cells = source.columns
    .filter((column) => located?.cells && column in located.cells)
    .map((column) => `${column}: ${cellText(located?.cells?.[column], t)}`);
  return (
    <LinkRow
      href={source.href}
      title={
        located?.number
          ? grouped
            ? t("Row {value0}", { value0: located.number })
            : t("{value0}, row {value1}", { value0: name, value1: located.number })
          : name
      }
      detail={
        <>
          {row?.status === "loading" ? <Skeleton className="mt-0.5 h-3 w-28" /> : null}
          {cells.length ? <span className="block">{cells.join(", ")}</span> : null}
          {!cells.length && source.columns.length ? <span className="block">{source.columns.join(", ")}</span> : null}
          {source.identity ? <span className="block">{source.identity}</span> : null}
          {source.citation ? <DocumentQuoteCitation citation={source.citation} href={null} /> : null}
          {row?.status === "error" ? (
            <span className="block">
              {row.missing
                ? t("This row is not in the table's current version.")
                : t("The row could not be read: {value0}", { value0: row.message })}
            </span>
          ) : null}
        </>
      }
    />
  );
}

/**
 * Sources a step at a time, grouped under the table or document each comes
 * from, so ten rows of one sheet read as one sheet. A lone source stands
 * without a heading.
 */
function SourceRows({ sources }: { sources: ValueSource[] }) {
  const { t } = useI18n();
  const { visible, more } = useStepped(sources);
  const counts = useMemo(
    () => new Map(groupSourcesByAsset(sources).map((group) => [group.key, group.sources.length])),
    [sources],
  );
  const groups = groupSourcesByAsset(visible);
  if (sources.length === 1 && groups[0]) {
    return <SourceRow source={groups[0].sources[0] as ValueSource} />;
  }
  return (
    <>
      {groups.map((group) => {
        const name = group.name ?? t(getAssetKindMeta(group.kind).displayName);
        const count = counts.get(group.key) ?? group.sources.length;
        return (
          <div key={group.key} role="group" aria-label={name}>
            <div className="flex items-baseline justify-between gap-2 px-3 pb-0.5 pt-1.5">
              <span className="min-w-0 break-words text-caption font-medium text-foreground">{name}</span>
              <span className="shrink-0 text-caption text-muted-foreground">
                {group.kind === "datatable"
                  ? t("{count, plural, one {# row} other {# rows}}", { count })
                  : t("{count, plural, one {# source} other {# sources}}", { count })}
              </span>
            </div>
            {group.sources.map((source) => (
              <SourceRow key={source.key} source={source} grouped />
            ))}
          </div>
        );
      })}
      {more}
    </>
  );
}

/** Sources grouped by the value they recorded: those that agree together,
 *  the most agreed-on first, then the ones whose value was replaced since. */
function SourcesByValue({ sources }: { sources: ValueSource[] }) {
  const { t } = useI18n();
  const { agreeing, superseded } = useMemo(() => groupSourcesByValue(sources), [sources]);
  const heading = (text: string) => (
    <div className="border-t border-border px-3 pb-0.5 pt-1.5 text-caption font-medium text-muted-foreground first:border-t-0">
      {text}
    </div>
  );
  return (
    <>
      {agreeing.length > 1
        ? agreeing.map((group, index) => (
            <div key={group.key} role="group">
              {heading(
                index === 0
                  ? t("{count, plural, one {# source recorded this value} other {# sources recorded this value}}", { count: group.sources.length })
                  : t("{count, plural, one {# source recorded another value} other {# sources recorded another value}}", { count: group.sources.length }),
              )}
              <SourceRows sources={group.sources} />
            </div>
          ))
        : agreeing[0] ? <SourceRows sources={agreeing[0].sources} /> : null}
      {superseded.length > 0 ? (
        <div role="group">
          {heading(t("{count, plural, one {# source recorded an earlier value, since replaced} other {# sources recorded earlier values, since replaced}}", { count: superseded.length }))}
          <SourceRows sources={superseded} />
        </div>
      ) : null}
    </>
  );
}

export function SourcesPanel({
  sources,
  empty,
  hasMore,
  loadingMore,
  onLoadMore,
}: {
  sources: ValueSource[];
  /** The value has no source because nothing has set it. */
  empty: boolean;
  hasMore: boolean;
  loadingMore: boolean;
  onLoadMore: () => void;
}) {
  const { t } = useI18n();
  if (sources.length === 0) {
    return (
      <p className="px-3 py-2 text-xs text-muted-foreground">
        {empty ? emptyValueText(t) : t("No source rows are recorded for this value.")}
      </p>
    );
  }
  return (
    <div>
      <SourceRows sources={sources} />
      {hasMore ? (
        <ListButton onClick={onLoadMore} disabled={loadingMore}>
          {loadingMore ? t("Loading...") : t("Load more sources")}
        </ListButton>
      ) : null}
    </div>
  );
}

/** A record merged into the value's entity, with its own value. */
function MergedRecordRow({ projectId, entityId, property }: { projectId: string | null; entityId: string; property: string }) {
  const { t } = useI18n();
  const record = useEntityRecord(entityId);
  if (!record || record.status === "loading") return <PanelSkeleton rows={1} />;
  if (record.status === "error") return <PanelError load={record} />;
  return (
    <LinkRow
      href={projectId ? entityPagePath(projectId, entityId) : null}
      title={record.data.canonical_name ?? t("Record")}
      detail={t("{value0}: {value1}", { value0: property, value1: cellText(record.data.properties?.[property], t) })}
    />
  );
}

function MergedRecords({ projectId, ids, property }: { projectId: string | null; ids: string[]; property: string }) {
  const { t } = useI18n();
  const { visible, more } = useStepped(ids);
  return (
    <div className="mt-1 border-t border-border pt-1">
      <div className="px-3 py-1 text-caption font-medium text-muted-foreground">
        {t("{count, plural, one {Merged with # other record} other {Merged with # other records}}", { count: ids.length })}
      </div>
      {/* The batch read answers only for live records; merged ones are read one by one. */}
      {visible.map((id) => (
        <MergedRecordRow key={id} projectId={projectId} entityId={id} property={property} />
      ))}
      {more}
    </div>
  );
}

export function WhyPanel({
  valueRef,
  projectId,
  provenance,
  sources,
  records,
  empty,
}: {
  valueRef: ValueRef & { property: string };
  projectId: string | null;
  provenance: ProvenancePages;
  sources: ValueSource[];
  /** The record, read once by the menu for its current value. */
  records: Load<ValueRecord[]> | null;
  /** The value has no source because nothing has set it. */
  empty: boolean;
}) {
  const { t } = useI18n();
  const entityId = valueRef.entityId ?? null;
  const { distinctValues, merged } = useMemo(
    () => ({
      distinctValues: valueAgreement(provenance.records).length,
      merged: contributingRecordIds(provenance.records).filter((id) => id !== entityId),
    }),
    [provenance.records, entityId],
  );
  const current = records?.status === "ready" ? records.data[0]?.properties?.[valueRef.property] : undefined;
  const conflict = distinctValues > 1 || provenance.summary?.has_conflict === true;
  return (
    <div className="py-1">
      {entityId ? (
        <div className="px-3 py-1.5">
          <div className="text-caption text-muted-foreground">{t("Current value")}</div>
          {records?.status === "loading" ? (
            <Skeleton className="mt-1 h-4 w-24" />
          ) : (
            <div className="break-words text-xs font-medium text-foreground">{cellText(current, t)}</div>
          )}
        </div>
      ) : null}
      <p className="px-3 py-1 text-caption text-muted-foreground">
        {sources.length === 0
          ? empty
            ? emptyValueText(t)
            : t("No source was recorded for this value.")
          : conflict
          ? t("{count, plural, one {# source} other {# sources}} recorded {value0} different values.", {
              count: sources.length,
              value0: Math.max(distinctValues, 2),
            })
          : t("{count, plural, one {# source recorded this value.} other {# sources agree on this value.}}", {
              count: sources.length,
            })}
      </p>
      <SourcesByValue sources={sources} />
      {records?.status === "error" ? <PanelError load={records} /> : null}
      {merged.length > 0 ? <MergedRecords projectId={projectId} ids={merged} property={valueRef.property} /> : null}
    </div>
  );
}
