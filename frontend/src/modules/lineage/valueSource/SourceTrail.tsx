import { IconLoader2 } from "@tabler/icons-react";
import { useId, useMemo, useState } from "react";
import { useI18n } from "@/lib/i18n";
import { TabStrip } from "@/components/ui/tab-strip";
import { getAssetKindMeta } from "@/modules/workspace/assetKindMeta";
import {
  ConnectorLogo,
  TRANSFORM_KIND_LOGOS,
} from "@/modules/workspace/runtimeLogos";
import {
  rowSelectorKey,
  type RowOrigin,
  type RowOriginProducer,
} from "./rowOriginApi";
import {
  trailRoots,
  valueCellFirst,
  valueTexts,
  type TrailHop,
  type TrailPath,
} from "./trailModel";
import { emptyValueText, producerHref, producerTitle } from "./trailText";
import {
  EdgeLabel,
  RowCells,
  TrailEdge,
  TrailEndNote,
  TrailLink,
  TrailNode,
} from "./SourceTrailSteps";
import { SheetOrigin } from "./SheetOrigin";
import { sheetPlace, summarizeTrail, type TrailSummary } from "./trailSummary";
import type { SourceTrail as Trail } from "./useSourceTrail";
import type { ValueSource } from "./valueSourceModel";
import { columnsAlongTrail, type TrailColumns } from "./trailColumns";
import { TrailTimestamp } from "./TrailTimestamp";

function tableRowHref(
  hop: TrailHop,
  projectId: string | null,
  columns: readonly string[] = [],
): string | null {
  if (!projectId || hop.load.status !== "ready") return null;
  const origin = hop.load.data;
  const rowKey =
    origin.row?.row_id ??
    ("rowKey" in hop.selector ? hop.selector.rowKey : hop.selector.rowId);
  return getAssetKindMeta("datatable").locationPath!(
    projectId,
    origin.table.id,
    {
      row_key: rowKey,
      columns: [...columns],
      ...(origin.transaction_id
        ? { transaction_id: origin.transaction_id }
        : {}),
    },
  );
}

/** What one trail needs to draw: the columns it follows, the value's text, its summary. */
interface TrailView {
  path: TrailPath;
  focused: Map<string, TrailColumns>;
  texts: ReadonlySet<string>;
  summary: TrailSummary;
  writtenAt: string | null;
}

function trailView(
  path: TrailPath,
  sources: readonly ValueSource[],
  columns: readonly string[],
  valueLabel: string,
): TrailView {
  const first = path.hops[0];
  const focused = columnsAlongTrail(path, sources, valueLabel);
  const texts =
    first?.load.status === "ready" && first.load.data.row
      ? valueTexts(first.load.data.row.cells, columns)
      : new Set<string>();
  const writtenAt =
    sources.find((source) =>
      trailRoots([source]).some((root) => rowSelectorKey(root) === first?.key),
    )?.writtenAt ?? null;
  return {
    path,
    focused,
    texts,
    summary: summarizeTrail(path, focused, texts),
    writtenAt,
  };
}

export function SourceTrailProgress() {
  const { t: i18nT } = useI18n();
  return (
    <p className="mb-3 flex items-center gap-2 text-sm text-muted-foreground" role="status">
      <IconLoader2 className="size-4 motion-safe:animate-spin" aria-hidden="true" />
      {i18nT("Following the value back to its source...")}
    </p>
  );
}

/**
 * Where a value came from, read top to bottom: the spreadsheet cell it
 * started in, each table row and step it passed through, and the value.
 * A value built from several rows has one trail per source row, one tab each.
 */
export function SourceTrail({
  trail,
  sources,
  empty,
  valueLabel,
  projectId,
  held,
}: {
  trail: Trail;
  sources: readonly ValueSource[];
  /** The value has no source because nothing has set it. */
  empty: boolean;
  /** "due_date on Soren Halvik installment 1". */
  valueLabel: string;
  projectId: string | null;
  /** Tables hidden until someone confirms a sheet change. */
  held: ReadonlySet<string>;
}) {
  const { t: i18nT } = useI18n();
  const baseId = useId();
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const views = useMemo(() => {
    const columns = sources.flatMap((source) => source.columns);
    return valueCellFirst(trail.paths, columns).map((path) =>
      trailView(path, sources, columns, valueLabel),
    );
  }, [trail.paths, sources, valueLabel]);

  if (views.length === 0) {
    return (
      <p className="px-5 py-4 text-sm text-muted-foreground">
        {empty
          ? emptyValueText(i18nT)
          : i18nT(
              "This value was not read from a table row, so it has no source trail. Full lineage shows what feeds it.",
            )}
      </p>
    );
  }
  const tabbed = views.length > 1;
  const selected =
    views.find((view) => view.path.key === selectedKey) ?? views[0];
  const sheets = views.filter((view) => view.path.end.kind === "sheet").length;
  const finding = views.some(
    ({ path }) =>
      path.end.kind === "loading" || (trail.refreshing && path.end.kind !== "sheet"),
  );
  return (
    <div
      className="h-full overflow-y-auto px-5 py-4"
      data-testid="source-trail"
    >
      {finding ? (
        <SourceTrailProgress />
      ) : sheets > 0 ? (
        <p className="mb-3 text-xs text-muted-foreground" role="status">
          {i18nT(
            "{count, plural, one {# trail reaches a spreadsheet cell.} other {# trails reach spreadsheet cells.}}",
            { count: sheets },
          )}
        </p>
      ) : null}
      {tabbed ? (
        <TabStrip
          label={i18nT("Source trails")}
          idPrefix={baseId}
          className="mb-4 gap-4 border-b border-border"
          tabs={views.map((view, index) => ({
            id: view.path.key,
            label: view.summary.sheet
              ? sheetPlace(view.summary.sheet, i18nT)
              : i18nT("Trail {value0}", { value0: index + 1 }),
          }))}
          value={selected.path.key}
          onChange={setSelectedKey}
        />
      ) : null}
      <section
        id={`${baseId}-panel`}
        role={tabbed ? "tabpanel" : undefined}
        aria-labelledby={
          tabbed ? `${baseId}-tab-${selected.path.key}` : undefined
        }
        aria-label={tabbed ? undefined : i18nT("Source trail")}
        data-testid="source-trail-path"
      >
        <TrailHeadline summary={selected.summary} />
        <TrailChain
          key={selected.path.key}
          view={selected}
          valueLabel={valueLabel}
          projectId={projectId}
          onOpen={trail.open}
          onLoadMore={trail.loadMore}
          loadingMore={trail.loadingMore}
          refreshing={trail.refreshing && selected.path.end.kind !== "sheet"}
          held={held}
        />
      </section>
    </div>
  );
}

/** Where on the sheet the value started, worded for the headline. */
function headlinePlace(
  sheet: NonNullable<TrailSummary["sheet"]>,
  i18nT: ReturnType<typeof useI18n>["t"],
): string {
  if (sheet.cells.length) {
    return i18nT("{count, plural, one {cell {cells}} other {cells {cells}}}", {
      count: sheet.cells.length,
      cells: sheet.cells.join(", "),
    });
  }
  if (sheet.row) return i18nT("row {value0}", { value0: sheet.row });
  return i18nT("a row");
}

/** The trail in one sentence: the cell it started in and how many steps away. */
function TrailHeadline({ summary }: { summary: TrailSummary }) {
  const { t: i18nT } = useI18n();
  const sheet = summary.sheet;
  if (!sheet) return null;
  return (
    <p className="mb-4 text-sm text-foreground">
      {i18nT("Came from {where} in {file}", {
        where: headlinePlace(sheet, i18nT),
        file: sheet.fileName || i18nT("Untitled spreadsheet"),
      })}
      <span className="text-muted-foreground">
        {` · ${i18nT(
          "{count, plural, =0 {synced directly, no transforms} one {# step away} other {# steps away}}",
          { count: summary.steps },
        )}`}
      </span>
    </p>
  );
}

function TrailChain({
  view,
  valueLabel,
  projectId,
  onOpen,
  onLoadMore,
  loadingMore,
  refreshing,
  held,
}: {
  view: TrailView;
  valueLabel: string;
  projectId: string | null;
  onOpen: (hopKey: string) => void;
  onLoadMore: (hopKey: string) => void;
  loadingMore: ReadonlySet<string>;
  refreshing: boolean;
  held: ReadonlySet<string>;
}) {
  const { t: i18nT } = useI18n();
  const { path, focused, texts } = view;
  // Top to bottom: where the value starts, then each row it passed through.
  const upward = [...path.hops].reverse();
  const last = upward[0];
  const lastOrigin = last?.load.status === "ready" ? last.load.data : null;
  const hopKey = "hopKey" in path.end ? path.end.hopKey : null;
  return (
    <ol>
      {path.end.kind === "sheet" && lastOrigin ? (
        <SheetOrigin
          origin={lastOrigin}
          texts={texts}
          focus={focused.get(last.key)}
        />
      ) : refreshing || path.end.kind === "loading" ? null : (
        <TrailEdge arrow={false}>
          <TrailEndNote
            end={path.end}
            origin={lastOrigin}
            onOpen={onOpen}
            onLoadMore={onLoadMore}
            loadingMore={hopKey !== null && loadingMore.has(hopKey)}
            held={held}
          />
        </TrailEdge>
      )}
      {upward.map((hop) => (
        <HopSteps
          key={hop.key}
          hop={hop}
          texts={texts}
          projectId={projectId}
          focus={focused.get(hop.key)}
          refreshing={refreshing}
        />
      ))}
      <TrailEdge />
      <TrailNode
        kind="entity"
        eyebrow={i18nT("Value")}
        title={valueLabel}
        last
        testId="source-trail-value"
      >
        <TrailTimestamp
          label={i18nT("Value recorded")}
          value={view.writtenAt}
        />
      </TrailNode>
    </ol>
  );
}

/** The step on the line above a row: its logo and name, and what it read. */
function ProducerEdge({
  producer,
  sources,
  projectId,
}: {
  producer: RowOriginProducer;
  sources: RowOrigin["sources"];
  projectId: string | null;
}) {
  const { t: i18nT } = useI18n();
  const Logo =
    producer.kind === "connector"
      ? ConnectorLogo
      : producer.language
        ? TRANSFORM_KIND_LOGOS[producer.language]
        : undefined;
  const href = producerHref(producer, projectId);
  const title = producerTitle(producer, i18nT);
  const transform = producer.kind !== "connector";
  const unlisted = sources ? sources.total - sources.listed : 0;
  return (
    <TrailEdge testId="source-trail-step">
      <EdgeLabel>
        {Logo ? <Logo size={14} aria-hidden /> : null}
        {href ? (
          <TrailLink href={href} className="min-w-0 break-words">
            {title}
          </TrailLink>
        ) : (
          <span className="min-w-0 break-words">{title}</span>
        )}
      </EdgeLabel>
      {transform ? (
        <>
          {sources && sources.status === "recorded" ? (
            <span className="mt-1 block text-xs text-muted-foreground">
              {i18nT(
                "{count, plural, one {Built this row from # input row.} other {Built this row from # input rows.}}",
                { count: sources.total + sources.unnamed },
              ) +
                (unlisted > 0
                  ? ` ${i18nT("Lodge keeps the first {value0} of them by name.", { value0: sources.listed })}`
                  : "") +
                (sources.withheld > 0
                  ? ` ${i18nT("{count, plural, one {# is in a table you cannot open.} other {# are in tables you cannot open.}}", { count: sources.withheld })}`
                  : "")}
            </span>
          ) : null}
          <TrailTimestamp
            label={i18nT("Latest run")}
            value={producer.last_run_at}
          />
        </>
      ) : null}
    </TrailEdge>
  );
}

/** The step that built a table row, then the row itself. */
function HopSteps({
  hop,
  texts,
  projectId,
  focus,
  refreshing,
}: {
  hop: TrailHop;
  texts: ReadonlySet<string>;
  projectId: string | null;
  focus?: TrailColumns;
  refreshing: boolean;
}) {
  const { t: i18nT } = useI18n();
  if (hop.load.status !== "ready" || !hop.load.data.row) return null;
  const origin = hop.load.data;
  const row = origin.row!;
  return (
    <>
      {origin.producer ? (
        <ProducerEdge
          producer={origin.producer}
          sources={refreshing ? null : origin.sources}
          projectId={projectId}
        />
      ) : (
        <TrailEdge />
      )}
      <TrailNode
        kind="datatable"
        eyebrow={i18nT("Table row")}
        title={i18nT("{value0}, row {value1}", {
          value0: origin.table.name,
          value1: row.number,
        })}
        href={tableRowHref(hop, projectId, focus?.names)}
        testId="source-trail-row"
      >
        <TrailTimestamp
          label={i18nT("This version saved")}
          value={origin.committed_at}
        />
        {origin.is_current === false ? (
          <p className="text-xs text-muted-foreground">
            {i18nT("Historical version · newer data is available")}
          </p>
        ) : null}
        <RowCells
          cells={row.cells}
          texts={texts}
          focus={focus}
          cellHref={(column) => tableRowHref(hop, projectId, [column])}
        />
      </TrailNode>
    </>
  );
}
