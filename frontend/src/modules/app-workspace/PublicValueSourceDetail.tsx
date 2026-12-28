import { IconChevronRight, IconExternalLink } from "@tabler/icons-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { extractErrorMessage } from "@/api/response";
import { Skeleton } from "@/components/ui/skeleton";
import { useI18n } from "@/lib/i18n";
import { ListButton } from "@/modules/lineage/valueSource/ListButton";
import { cellText } from "@/modules/lineage/valueSource/trailText";
import { useStepped } from "@/modules/lineage/valueSource/useStepped";
import { ValueMenuHeader } from "@/modules/lineage/valueSource/ValueMenuHeader";
import type { ValueRef } from "@/modules/lineage/valueSource/valueMenuRequest";
import type { PublicAppTransport } from "./publicAppBridge";
import { lineageText, type LineageSummary } from "@/modules/lineage/valueSource/lineageSummary";
import {
  fieldLabel,
  kindLabel,
  linksIn,
  originLabel,
  readPublicValueSource,
  type PublicLineageStep,
  type PublicValueSource,
  type PublicValueSourceItem,
} from "./publicValueSource";

type DetailState =
  | { status: "loading" }
  | { status: "hidden" }
  | { status: "failed"; message: string }
  | { status: "ready"; data: PublicValueSource; loadingMore: boolean; moreFailed: string | null };

/** Merges the next page of sources into what is shown; the chain stays the first page's. */
function withPage(current: PublicValueSource, page: PublicValueSource): PublicValueSource {
  return {
    ...current,
    sources: [...current.sources, ...page.sources],
    next_cursor: page.next_cursor,
    withheld: current.withheld || page.withheld,
  };
}

/** One value's sources and upstream chain, read with the viewer's own app
 *  credential. The server leaves out whatever the viewer may not see. */
function usePublicValueSource(transport: PublicAppTransport, valueRef: ValueRef) {
  const { t: i18nT } = useI18n();
  const [state, setState] = useState<DetailState>({ status: "loading" });
  const signal = useRef<AbortSignal | null>(null);
  const failure = useCallback(
    (error: unknown) => extractErrorMessage(error, i18nT("Could not load")),
    [i18nT],
  );

  useEffect(() => {
    const abort = new AbortController();
    signal.current = abort.signal;
    setState({ status: "loading" });
    readPublicValueSource(transport, valueRef, null, abort.signal).then(
      (data) => {
        if (abort.signal.aborted) return;
        setState(data ? { status: "ready", data, loadingMore: false, moreFailed: null } : { status: "hidden" });
      },
      (error: unknown) => {
        if (!abort.signal.aborted) setState({ status: "failed", message: failure(error) });
      },
    );
    return () => abort.abort();
  }, [transport, valueRef, failure]);

  const loadMore = useCallback(() => {
    const active = signal.current;
    if (!active || state.status !== "ready" || state.loadingMore || !state.data.next_cursor) return;
    setState({ ...state, loadingMore: true, moreFailed: null });
    const settle = (next: (current: DetailState & { status: "ready" }) => DetailState) =>
      setState((current) => (current.status === "ready" && !active.aborted ? next(current) : current));
    readPublicValueSource(transport, valueRef, state.data.next_cursor, active).then(
      (page) =>
        settle((current) => ({
          ...current,
          loadingMore: false,
          // A page the viewer may no longer read ends the list there.
          data: page ? withPage(current.data, page) : { ...current.data, next_cursor: null, withheld: true },
        })),
      (error: unknown) =>
        settle((current) => ({ ...current, loadingMore: false, moreFailed: failure(error) })),
    );
  }, [state, transport, valueRef, failure]);

  return { state, loadMore };
}

/** Said wherever something exists that the viewer may not see, never what. */
function WithheldNote() {
  const { t: i18nT } = useI18n();
  return <p className="px-3 py-1.5 text-caption text-muted-foreground">{i18nT("Some sources aren't shared with you.")}</p>;
}

function SectionTitle({ children }: { children: string }) {
  return <h3 className="px-3 pb-0.5 pt-2 text-caption font-medium uppercase text-muted-foreground">{children}</h3>;
}

/** The cells of ``entries`` as a list of column and value. */
function Cells({ entries, read = false }: { entries: [string, unknown][]; read?: boolean }) {
  const { t: i18nT } = useI18n();
  return (
    <dl className="mt-1 grid grid-cols-[minmax(0,auto)_minmax(0,1fr)] gap-x-3 gap-y-0.5 text-caption">
      {entries.map(([column, value]) => (
        <div key={column} className="contents">
          <dt className="break-words text-muted-foreground">{fieldLabel(column)}</dt>
          <dd className={read ? "break-words font-medium text-foreground" : "break-words"}>{cellText(value, i18nT)}</dd>
        </div>
      ))}
    </dl>
  );
}

/** The rest of a source row, for a viewer who asks for it. Empty cells say nothing. */
function RestOfRow({ entries }: { entries: [string, unknown][] }) {
  const { visible, more } = useStepped(entries);
  return (
    <>
      <Cells entries={visible} />
      {more}
    </>
  );
}

/** The cell the value was read from and where to open it; the whole row on request. */
function SourceRowCells({ row }: { row: NonNullable<PublicValueSourceItem["row"]> }) {
  const { t: i18nT } = useI18n();
  const [whole, setWhole] = useState(false);
  const cells = Object.entries(row.cells);
  const read = cells.filter(([column]) => row.columns.includes(column));
  const rest = cells.filter(
    ([column, value]) => !row.columns.includes(column) && value !== null && value !== undefined && value !== "",
  );
  return (
    <>
      {read.length > 0 ? <Cells entries={read} read /> : null}
      {linksIn(cells.map(([, value]) => value)).map((link) => (
        <a
          key={link.href}
          href={link.href}
          target="_blank"
          rel="noopener noreferrer"
          data-menu-item
          className="mt-1.5 flex w-fit items-center gap-1 text-caption font-medium text-primary hover:underline"
        >
          {link.isSheet ? i18nT("Open Google Sheet") : i18nT("Open {value0}", { value0: link.host })}
          <IconExternalLink size={12} aria-hidden />
        </a>
      ))}
      {rest.length > 0 ? (
        <button
          type="button"
          data-menu-item
          aria-expanded={whole}
          onClick={() => setWhole(!whole)}
          className="mt-1.5 block text-caption text-muted-foreground hover:text-foreground hover:underline"
        >
          {whole ? i18nT("Hide the rest of the row") : i18nT("Show the whole row")}
        </button>
      ) : null}
      {whole ? <RestOfRow entries={rest} /> : null}
    </>
  );
}

/** One row or passage; under its asset's heading when ``grouped``. */
function SourceItem({ item, grouped = false }: { item: PublicValueSourceItem; grouped?: boolean }) {
  const { t: i18nT } = useI18n();
  const origin = originLabel(item);
  return (
    <li className="px-3 py-1.5 text-xs">
      {grouped ? null : (
        <>
          <div className="flex items-baseline justify-between gap-2">
            <span className="min-w-0 break-words font-medium">{item.name ?? kindLabel(item.kind, i18nT)}</span>
            <span className="shrink-0 text-caption text-muted-foreground">{kindLabel(item.kind, i18nT)}</span>
          </div>
          {origin ? <div className="break-words text-caption text-muted-foreground">{origin}</div> : null}
        </>
      )}
      {item.row?.number != null ? (
        <div className="text-caption text-muted-foreground">{i18nT("Row {value0}", { value0: item.row.number })}</div>
      ) : null}
      {item.page != null ? (
        <div className="text-caption text-muted-foreground">{i18nT("Page {value0}", { value0: item.page })}</div>
      ) : null}
      {item.quote ? (
        <blockquote className="mt-1 border-l-2 border-border pl-2 text-caption italic">{item.quote}</blockquote>
      ) : null}
      {item.row ? <SourceRowCells row={item.row} /> : null}
    </li>
  );
}

function Sources({
  data,
  loadingMore,
  moreFailed,
  onLoadMore,
}: {
  data: PublicValueSource;
  loadingMore: boolean;
  moreFailed: string | null;
  onLoadMore: () => void;
}) {
  const { t: i18nT } = useI18n();
  const { visible, more } = useStepped(data.sources);
  const groups = groupByAsset(visible);
  return (
    <section>
      <SectionTitle>{i18nT("Sources")}</SectionTitle>
      {data.sources.length === 0 ? (
        <p className="px-3 py-1.5 text-caption text-muted-foreground">{i18nT("No source recorded")}</p>
      ) : data.sources.length === 1 && data.sources[0] ? (
        <ul>
          <SourceItem item={data.sources[0]} />
        </ul>
      ) : (
        groups.map((group) => {
          const first = group.items[0] as PublicValueSourceItem;
          const origin = originLabel(first);
          const name = first.name ?? kindLabel(first.kind, i18nT);
          return (
            <div key={group.key} role="group" aria-label={name}>
              <div className="flex items-baseline justify-between gap-2 px-3 pt-1.5 text-xs">
                <span className="min-w-0 break-words font-medium">{name}</span>
                <span className="shrink-0 text-caption text-muted-foreground">
                  {first.kind === "datatable"
                    ? i18nT("{count, plural, one {# row} other {# rows}}", { count: group.items.length })
                    : kindLabel(first.kind, i18nT)}
                </span>
              </div>
              {origin ? <div className="break-words px-3 text-caption text-muted-foreground">{origin}</div> : null}
              <ul>
                {group.items.map((item, index) => (
                  <SourceItem key={`${item.row?.number ?? ""}:${item.page ?? ""}:${index}`} item={item} grouped />
                ))}
              </ul>
            </div>
          );
        })
      )}
      {more}
      {!more && data.next_cursor ? (
        <ListButton onClick={onLoadMore} disabled={loadingMore}>
          {loadingMore ? i18nT("Loading...") : i18nT("Load more sources")}
        </ListButton>
      ) : null}
      {moreFailed ? <p role="alert" className="px-3 py-1 text-caption text-destructive">{moreFailed}</p> : null}
    </section>
  );
}

/** Sources grouped by the asset each comes from, in first-seen order. */
function groupByAsset(items: readonly PublicValueSourceItem[]) {
  const groups = new Map<string, { key: string; items: PublicValueSourceItem[] }>();
  items.forEach((item, index) => {
    // A source the server names no id for stands alone.
    const key = item.id ? `${item.kind}:${item.id}` : `item:${index}`;
    const group = groups.get(key) ?? { key, items: [] };
    group.items.push(item);
    groups.set(key, group);
  });
  return [...groups.values()];
}

/** The furthest-upstream steps the viewer may see, and how far they are. */
function upstreamSummary(steps: readonly PublicLineageStep[]): LineageSummary {
  const deepest = steps.reduce((depth, step) => Math.max(depth, step.depth), 0);
  const far = steps.filter((step) => step.depth === deepest);
  const named = [...new Set(far.map((step) => step.name).filter((name): name is string => Boolean(name)))];
  return {
    originals: named,
    unnamedOriginals: far.filter((step) => !step.name).length,
    steps: deepest,
    partial: false,
  };
}

/** Every step upstream of the value, nearest first. */
function Lineage({ steps }: { steps: PublicLineageStep[] }) {
  const { t: i18nT } = useI18n();
  const { visible, more } = useStepped(steps);
  return (
    <>
      <ol>
        {visible.map((step) => (
          <li key={`${step.kind}:${step.id}`} className="flex items-baseline justify-between gap-2 px-3 py-1 text-xs">
            <span className="min-w-0 break-words" style={{ paddingLeft: `${Math.min(step.depth - 1, 6) * 8}px` }}>
              {step.name ?? kindLabel(step.kind, i18nT)}
            </span>
            <span className="shrink-0 text-caption text-muted-foreground">{kindLabel(step.kind, i18nT)}</span>
          </li>
        ))}
      </ol>
      {more}
    </>
  );
}

/** The detail of one tagged value in a published app: its sources, and what is
 *  upstream of it when asked, each piece only as far as the viewer may see. */
export function PublicValueSourceDetail({
  transport,
  valueRef,
  onBack,
}: {
  transport: PublicAppTransport;
  valueRef: ValueRef;
  onBack: (() => void) | null;
}) {
  const { t: i18nT } = useI18n();
  const { state, loadMore } = usePublicValueSource(transport, valueRef);
  const [showingLineage, setShowingLineage] = useState(false);
  const name = state.status === "ready" ? state.data.name : null;
  const title = valueRef.property ? fieldLabel(valueRef.property) : (name ?? i18nT("Value"));
  if (showingLineage && state.status === "ready") {
    return (
      <>
        <ValueMenuHeader
          title={i18nT("Lineage")}
          subtitle={valueRef.property && name ? `${title} · ${name}` : title}
          onBack={() => setShowingLineage(false)}
        />
        <div className="min-h-0 overflow-y-auto py-1">
          <p className="px-3 py-1 text-caption text-muted-foreground">
            {lineageText(upstreamSummary(state.data.lineage), i18nT)}
          </p>
          <Lineage steps={state.data.lineage} />
          {state.data.withheld ? <WithheldNote /> : null}
        </div>
      </>
    );
  }
  return (
    <>
      <ValueMenuHeader title={title} subtitle={valueRef.property ? name : null} onBack={onBack} />
      <div className="min-h-0 overflow-y-auto pb-1">
        {state.status === "loading" ? (
          <div className="space-y-2 px-3 py-2">
            <Skeleton className="h-3 w-40" />
            <Skeleton className="h-3 w-28" />
          </div>
        ) : state.status === "hidden" ? (
          <p className="px-3 py-2 text-caption text-muted-foreground">{i18nT("This value isn't shared with you.")}</p>
        ) : state.status === "failed" ? (
          <p role="alert" className="px-3 py-2 text-caption text-destructive">{state.message}</p>
        ) : (
          <>
            <Sources
              data={state.data}
              loadingMore={state.loadingMore}
              moreFailed={state.moreFailed}
              onLoadMore={loadMore}
            />
            {state.data.withheld ? <WithheldNote /> : null}
          </>
        )}
      </div>
      {state.status === "ready" && state.data.lineage.length > 0 ? (
        <button
          type="button"
          data-menu-item
          onClick={() => setShowingLineage(true)}
          className="flex shrink-0 items-center justify-between gap-2 border-t border-border px-3 py-2 text-left text-xs hover:bg-surface-hover focus-visible:bg-surface-hover"
        >
          <span className="shrink-0">{i18nT("Show lineage")}</span>
          <span className="flex min-w-0 items-center gap-1 text-caption text-muted-foreground">
            <span className="truncate">{lineageText(upstreamSummary(state.data.lineage), i18nT)}</span>
            <IconChevronRight size={12} aria-hidden className="shrink-0" />
          </span>
        </button>
      ) : null}
    </>
  );
}
