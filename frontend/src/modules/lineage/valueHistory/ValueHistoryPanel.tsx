import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { extractErrorMessage } from "@/api/response";
import { Skeleton } from "@/components/ui/skeleton";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { ListButton } from "../valueSource/ListButton";
import { ValueMenuHeader } from "../valueSource/ValueMenuHeader";
import type { ValueRef } from "../valueSource/valueMenuRequest";
import type {
  HistoryEvent,
  HistoryReader,
  HistoryRecord,
  RecordSetBatch,
  RecordSetHistory,
  ValueHistory,
} from "./valueHistoryApi";
import { IconChevronRight, IconArrowLeft, IconTable, IconFilePlus, IconMinus, IconPlus, IconPencil, IconRefresh, IconGitMerge, IconRestore } from "@tabler/icons-react";
import { causeText, changeText, upstreamLines } from "./valueHistoryText";

/** One value, or the set of records a computed value counts. */
export type HistoryTarget =
  | { kind: "value"; ref: ValueRef }
  | { kind: "records"; entityIds: readonly string[] };

type Page<T> =
  | { status: "loading" }
  | { status: "hidden" }
  | { status: "failed"; message: string }
  | { status: "ready"; data: T; loadingMore: boolean; moreFailed: string | null };

/**
 * Reads a paged history: the first page on mount, older pages on demand, each
 * appended. A page the reader may no longer read ends the list there.
 */
function usePagedHistory<T extends { next_cursor: string | null }>(
  read: (cursor: string | null, signal: AbortSignal) => Promise<T | null>,
  merge: (current: T, page: T) => T,
) {
  const { t: i18nT } = useI18n();
  const [state, setState] = useState<Page<T>>({ status: "loading" });
  const signal = useRef<AbortSignal | null>(null);
  const failure = useCallback(
    (error: unknown) => extractErrorMessage(error, i18nT("Could not load the history")),
    [i18nT],
  );

  useEffect(() => {
    const abort = new AbortController();
    signal.current = abort.signal;
    setState({ status: "loading" });
    read(null, abort.signal).then(
      (data) => {
        if (abort.signal.aborted) return;
        setState(data ? { status: "ready", data, loadingMore: false, moreFailed: null } : { status: "hidden" });
      },
      (error: unknown) => {
        if (!abort.signal.aborted) setState({ status: "failed", message: failure(error) });
      },
    );
    return () => abort.abort();
  }, [read, failure]);

  const loadMore = useCallback(() => {
    const active = signal.current;
    if (!active || state.status !== "ready" || state.loadingMore || !state.data.next_cursor) return;
    setState({ ...state, loadingMore: true, moreFailed: null });
    const settle = (next: (current: Page<T> & { status: "ready" }) => Page<T>) =>
      setState((current) => (current.status === "ready" && !active.aborted ? next(current) : current));
    read(state.data.next_cursor, active).then(
      (page) =>
        settle((current) => ({
          ...current,
          loadingMore: false,
          data: page ? merge(current.data, page) : { ...current.data, next_cursor: null },
        })),
      (error: unknown) => settle((current) => ({ ...current, loadingMore: false, moreFailed: failure(error) })),
    );
  }, [state, read, merge, failure]);

  return { state, loadMore };
}

const DAY: Intl.DateTimeFormatOptions = { year: "numeric", month: "short", day: "numeric" };
const MOMENT: Intl.DateTimeFormatOptions = { ...DAY, hour: "numeric", minute: "2-digit" };

function When({ at }: { at: string | null }) {
  const { t: i18nT, formatDateTime } = useI18n();
  if (!at) return <span className="shrink-0 text-caption text-muted-foreground">{i18nT("Not recorded")}</span>;
  return (
    <time dateTime={at} className="shrink-0 text-caption text-muted-foreground">
      {formatDateTime(at, MOMENT)}
    </time>
  );
}

function Note({ children }: { children: string }) {
  return <p className="px-3 py-1.5 text-caption text-muted-foreground">{children}</p>;
}

/** A row's secondary detail, hidden until asked for. */
function Disclosure({ label, children }: { label: string; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        className="mt-1 flex items-center gap-1 text-caption font-medium text-primary hover:underline focus-visible:outline-none focus-visible:underline"
      >
        <IconChevronRight size={14} aria-hidden className={open ? "rotate-90" : ""} />{label}
      </button>
      {open ? <div className="mt-0.5">{children}</div> : null}
    </>
  );
}

function EventRow({ event }: { event: HistoryEvent }) {
  const { t: i18nT, formatDateTime } = useI18n();
  const why = upstreamLines(event.cause, i18nT);
  const from = event.kind === "dated" && event.valid_from ? formatDateTime(event.valid_from, DAY) : null;
  const held = from ? i18nT("Holds from {value0}", { value0: from }) : null;
  const removed = event.kind === "removed" || event.kind === "source_row_removed";
  const added = event.kind === "source_row_added";
  const Change = removed ? IconMinus : added ? IconPlus : event.kind === "created" ? IconFilePlus
    : event.kind === "merge" ? IconGitMerge : event.kind === "restored" ? IconRestore : IconPencil;
  const Origin = event.cause?.kind === "mapping_run" ? IconRefresh : null;
  return (
    <li className="border-b px-3 py-3 text-sm [overflow-wrap:anywhere]">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="flex min-w-0 items-center gap-2 font-semibold">
          <Change aria-hidden size={24} className={cn("shrink-0 rounded p-1", removed
            ? "bg-rose-500/10 text-rose-700 dark:text-rose-400"
            : added ? "bg-emerald-500/10 text-emerald-700 dark:text-emerald-400"
            : "bg-blue-500/10 text-blue-700 dark:text-blue-300")} />
          {event.kind === "created" ? i18nT("Record created") : changeText(event, i18nT)}
        </p>
        <When at={event.at} />
      </div>
      {event.source && <div className="mt-2 flex items-center gap-2 font-medium">
        <IconTable size={16} className="shrink-0" aria-hidden />
        <span>{event.source.name} · {event.source.column}</span>
      </div>}
      <div className="mt-1 flex items-center gap-2 text-xs leading-5 text-muted-foreground">
        {Origin && <Origin size={16} className="shrink-0 text-emerald-700 dark:text-emerald-400" aria-hidden />}
        {causeText(event.cause, i18nT)}
      </div>
      {held ? <div className="text-caption text-muted-foreground">{held}</div> : null}
      {event.note ? <div className="break-words text-caption italic text-muted-foreground">{event.note}</div> : null}
      {why.length ? (
        <Disclosure label={i18nT("Sync details")}>
          <ul className="list-disc pl-4 text-caption text-muted-foreground">
            {why.map((line, index) => (
              <li key={index} className="break-words">{line}</li>
            ))}
          </ul>
        </Disclosure>
      ) : null}
    </li>
  );
}

function mergeValuePages(current: ValueHistory, page: ValueHistory): ValueHistory {
  return {
    ...current,
    events: [...current.events, ...page.events],
    sources: [...current.sources, ...page.sources],
    next_cursor: page.next_cursor,
    withheld: current.withheld || page.withheld,
  };
}

function ValueEvents({ reader, valueRef }: { reader: Pick<HistoryReader, "value">; valueRef: ValueRef }) {
  const { t: i18nT, formatNumber } = useI18n();
  const read = useCallback(
    (cursor: string | null, signal: AbortSignal) => reader.value(valueRef, cursor, signal),
    [reader, valueRef],
  );
  const { state, loadMore } = usePagedHistory(read, mergeValuePages);
  if (state.status !== "ready") return <PageState state={state} />;
  const { data } = state;
  const gone = data.sources.filter((source) => source.older_versions_gone);
  const capped = Object.values(data.truncated);
  return (
    <>
      {data.events.length === 0 ? (
        <Note>{i18nT("No changes recorded")}</Note>
      ) : (
        <ol aria-label={i18nT("Changes, newest first")}>
          {data.events.map((event, index) => (
            <EventRow key={`${event.kind}:${event.at ?? ""}:${index}`} event={event} />
          ))}
        </ol>
      )}
      {data.next_cursor ? (
        <ListButton onClick={loadMore} disabled={state.loadingMore}>
          {state.loadingMore ? i18nT("Loading...") : i18nT("Load older changes")}
        </ListButton>
      ) : null}
      {state.moreFailed ? <p role="alert" className="px-3 py-1 text-caption text-destructive">{state.moreFailed}</p> : null}
      {capped.length ? (
        <Note>
          {i18nT("Only the latest changes of each kind are listed here; {value0} are recorded in all.", {
            value0: formatNumber(capped.reduce((sum, count) => sum + count, 0)),
          })}
        </Note>
      ) : null}
      {gone.map((source) => (
        <Note key={source.name}>
          {i18nT("Older versions of {value0} are no longer kept.", { value0: source.name })}
        </Note>
      ))}
      {data.withheld ? <Note>{i18nT("Some sources aren't shared with you.")}</Note> : null}
    </>
  );
}

function RecordNames({ reader, records, total, more }: { reader: HistoryReader; records: HistoryRecord[]; total: number; more: ReactNode }) {
  const { t: i18nT } = useI18n();
  const [selected, setSelected] = useState<ValueRef | null>(null);
  return (
    <>
      <ul className="divide-y divide-border">
        {records.map((record) => {
          const [name, ...details] = (record.name || i18nT("Untitled record")).split(" / ");
          const expanded = selected?.entityId === record.id;
          return (
            <li key={record.id} className="text-sm [overflow-wrap:anywhere]">
              <button type="button" data-menu-item aria-expanded={expanded}
                onClick={() => setSelected(expanded ? null : { entityId: record.id })}
                className="block w-full py-2.5 text-left hover:bg-surface-hover">
                <span className="flex items-center justify-between gap-2 font-medium">
                  {name}<IconChevronRight size={14} aria-hidden className={cn("shrink-0", expanded && "rotate-90")} />
                </span>
                {details.length > 0 && <span className="mt-0.5 block text-xs leading-5 text-muted-foreground">{details.join(" / ")}</span>}
                {!record.counted_now && <span className="mt-1 block text-xs font-medium text-amber-700 dark:text-amber-400">{i18nT("No longer counted")}</span>}
              </button>
              {expanded && selected && (
                <div className="mb-2 rounded border bg-background">
                  <p className="border-b px-3 py-1.5 text-xs font-medium">{i18nT("Record history")}</p>
                  <ValueEvents reader={reader} valueRef={selected} />
                </div>
              )}
            </li>
          );
        })}
      </ul>
      {records.length < total ? more : null}
    </>
  );
}

/** The records one change added or removed, a page at a time. */
function BatchSideList({
  reader,
  entityIds,
  batch,
  side,
  asOf,
}: {
  reader: HistoryReader;
  entityIds: readonly string[];
  batch: RecordSetBatch;
  side: "entered" | "left";
  asOf: string;
}) {
  const { t: i18nT } = useI18n();
  const total = side === "entered" ? batch.entered_count : batch.left_count;
  const [records, setRecords] = useState<HistoryRecord[]>(side === "entered" ? batch.entered : batch.left);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const abort = useRef<AbortController | null>(null);
  useEffect(() => () => abort.current?.abort(), []);
  if (total === 0) return null;
  const showMore = () => {
    abort.current?.abort();
    const controller = new AbortController();
    abort.current = controller;
    setLoading(true);
    setFailed(null);
    reader.batch(entityIds, batch.key, side, records.length, asOf, controller.signal).then(
      (page) => {
        if (controller.signal.aborted) return;
        setLoading(false);
        if (page) setRecords((current) => [...current, ...page.records]);
        else setFailed(i18nT("These records are no longer shared with you."));
      },
      (error: unknown) => {
        if (controller.signal.aborted) return;
        setLoading(false);
        setFailed(extractErrorMessage(error, i18nT("Could not load")));
      },
    );
  };
  return (
    <div className="mt-1">
      <RecordNames
        reader={reader}
        records={records}
        total={total}
        more={
          <ListButton onClick={showMore} disabled={loading}>
            {loading ? i18nT("Loading...") : i18nT("Show {value0} more", { value0: total - records.length })}
          </ListButton>
        }
      />
      {failed ? <p role="alert" className="text-caption text-destructive">{failed}</p> : null}
    </div>
  );
}

function BatchSummary({ batch }: { batch: RecordSetBatch }) {
  const { t: i18nT, formatNumber } = useI18n();
  const count = batch.entered_count + batch.left_count;
  return (
    <div className="min-w-0 flex-1 text-left text-xs">
      <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1">
        <When at={batch.at} />
        <strong className="tabular-nums text-sm">{i18nT("{value0} → {value1} records", {
          value0: formatNumber(batch.count_before), value1: formatNumber(batch.count_after),
        })}</strong>
      </div>
      <div className="my-1.5 flex flex-wrap items-center gap-2 font-medium tabular-nums">
        <span className="inline-flex h-1.5 w-16 overflow-hidden rounded-full bg-muted" aria-hidden>
          {count > 0 && <>
            <span className="bg-emerald-500" style={{width: batch.entered_count/count*100+"%"}}/>
            <span className="flex-1 bg-rose-500" />
          </>}
        </span>
        {batch.entered_count > 0 && <span className="text-emerald-700 dark:text-emerald-400">{i18nT("{count} added", {count: formatNumber(batch.entered_count)})}</span>}
        {batch.left_count > 0 && <span className="text-rose-700 dark:text-rose-400">{i18nT("{count} removed", {count: formatNumber(batch.left_count)})}</span>}
      </div>
      <p className="leading-5 [overflow-wrap:anywhere]">{causeText(batch.cause, i18nT)}</p>
    </div>
  );
}

function BatchDetail({ batch, reader, entityIds, asOf, back }: {
  batch: RecordSetBatch; reader: HistoryReader; entityIds: readonly string[]; asOf: string; back: () => void;
}) {
  const { t: i18nT, formatNumber } = useI18n();
  const [side,setSide] = useState<"entered"|"left">(batch.entered_count ? "entered" : "left");
  const why = upstreamLines(batch.cause, i18nT);
  const scroller = useRef<HTMLDivElement>(null);
  return (
    <div className="flex min-h-0 flex-col text-sm">
      <button type="button" data-menu-item onClick={back}
        className="flex shrink-0 items-center gap-1 border-b px-3 py-2 text-xs font-medium hover:bg-surface-hover">
        <IconArrowLeft size={14} aria-hidden/>{i18nT("All changes")}
      </button>
      <div ref={scroller} className="min-h-0 overflow-y-auto px-3">
        <div className="py-2"><BatchSummary batch={batch}/></div>
        {why.length > 0 && <ul className="mb-2 space-y-1 border-l-2 border-border pl-2 text-xs leading-5 text-muted-foreground">
          {why.map((line,i) => <li key={i} className="[overflow-wrap:anywhere]">{line}</li>)}
        </ul>}
        <div className="sticky top-0 flex gap-4 border-b bg-popover">
          {(["entered","left"] as const).map(key => {
            const total = key==="entered" ? batch.entered_count : batch.left_count;
            return total > 0 && <button key={key} type="button" data-menu-item aria-pressed={key===side}
              className={cn("border-b-2 py-2 text-xs font-semibold", side===key ? "border-foreground":"border-transparent text-muted-foreground")}
              onClick={()=>{setSide(key); if(scroller.current) scroller.current.scrollTop=0;}}>
              {key==="entered" ? i18nT("Added ({count})",{count:formatNumber(total)}) : i18nT("Removed ({count})",{count:formatNumber(total)})}
            </button>;
          })}
        </div>
        {(["entered","left"] as const).map(key=> <div key={key} hidden={side!==key} inert={side!==key}>
          <BatchSideList reader={reader} entityIds={entityIds} batch={batch} side={key} asOf={asOf}/>
        </div>)}
      </div>
    </div>
  );
}

function mergeSetPages(current: RecordSetHistory, page: RecordSetHistory): RecordSetHistory {
  return { ...current, batches: [...current.batches, ...page.batches], next_cursor: page.next_cursor };
}

function RecordSetEvents({ reader, entityIds }: { reader: HistoryReader; entityIds: readonly string[] }) {
  const { t: i18nT, formatNumber } = useI18n();
  const read = useCallback(
    (cursor: string | null, signal: AbortSignal) => reader.records(entityIds, cursor, signal),
    [reader, entityIds],
  );
  const { state, loadMore } = usePagedHistory(read, mergeSetPages);
  const [selected,setSelected] = useState<string | null>(null);

  const origin = useRef<HTMLButtonElement>(null);
  const detail = useRef<HTMLDivElement>(null);
  if (state.status !== "ready") return <PageState state={state} />;
  const { data } = state;
  const batch = data.batches.find(b => b.key === selected);
  return (
    <>
      {batch && <div ref={detail} className="flex min-h-0 flex-col">
        <BatchDetail batch={batch} reader={reader} entityIds={entityIds} asOf={data.as_of}
          back={()=>{setSelected(null);requestAnimationFrame(()=>origin.current?.focus());}} />
      </div>}
      <div hidden={!!batch} inert={!!batch} className="min-h-0 overflow-y-auto">
        <div className="border-b bg-muted/40 px-3 py-2 text-xs [overflow-wrap:anywhere]">
          <p className="font-medium">{i18nT("Visible records · {value0} ({value1})", {
            value0: formatNumber(data.count_now), value1: data.types.join(", "),
          })}</p>
          <p className="mt-1 text-muted-foreground">{i18nT("Changes in record count only. Past totals aren’t available.")}</p>
        </div>
        {data.batches.length === 0 ? <Note>{i18nT("No changes recorded")}</Note> : (
          <ol className="divide-y" aria-label={i18nT("Changes, newest first")}>
            {data.batches.map(b => <li key={b.key}>
              <button type="button" data-menu-item className="flex w-full items-center gap-2 px-3 py-3 hover:bg-surface-hover focus-visible:bg-surface-hover"
                onClick={e=>{origin.current=e.currentTarget;setSelected(b.key);requestAnimationFrame(()=>detail.current?.querySelector("button")?.focus());}}>
                <BatchSummary batch={b}/><IconChevronRight size={16} aria-hidden className="shrink-0 text-muted-foreground"/>
              </button>
            </li>)}
          </ol>
        )}
        {data.next_cursor && <ListButton onClick={loadMore} disabled={state.loadingMore}>
          {state.loadingMore ? i18nT("Loading...") : i18nT("Load older changes")}
        </ListButton>}
        {state.moreFailed && <p role="alert" className="px-3 py-1 text-caption text-destructive">{state.moreFailed}</p>}
      </div>
    </>
  );
}

function PageState({ state }: { state: Page<unknown> }) {
  const { t: i18nT } = useI18n();
  if (state.status === "loading") {
    return (
      <div className="space-y-2 px-3 py-2" aria-busy>
        <Skeleton className="h-3 w-40" />
        <Skeleton className="h-3 w-28" />
        <Skeleton className="h-3 w-36" />
      </div>
    );
  }
  if (state.status === "hidden") return <Note>{i18nT("This value's history isn't shared with you.")}</Note>;
  if (state.status === "failed") {
    return <p role="alert" className="px-3 py-2 text-caption text-destructive">{state.message}</p>;
  }
  return null;
}

/**
 * A value's history in the value menu: each change, newest first, with who or
 * what made it. `reader` carries the credential (a Lodge session or a
 * published app viewer's), so the server answers only what this reader may see.
 */
export function ValueHistoryPanel({
  reader,
  target,
  title,
  subtitle,
  onBack,
  className,
}: {
  reader: HistoryReader;
  target: HistoryTarget;
  title: string;
  subtitle?: string | null;
  onBack: (() => void) | null;
  className?: string;
}) {
  const { t: i18nT } = useI18n();
  return (
    <>
      <ValueMenuHeader title={target.kind === "records" ? i18nT("Record history") : i18nT("History")} subtitle={subtitle ? `${title} · ${subtitle}` : title} onBack={onBack} />
      <div className={cn("min-h-0 pb-1", target.kind === "records" ? "flex flex-col" : "overflow-y-auto", className)}>
        {target.kind === "value" ? (
          <ValueEvents reader={reader} valueRef={target.ref} />
        ) : (
          <RecordSetEvents reader={reader} entityIds={target.entityIds} />
        )}
      </div>
    </>
  );
}
