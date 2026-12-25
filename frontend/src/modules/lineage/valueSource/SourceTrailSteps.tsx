import { IconExternalLink } from "@tabler/icons-react";
import { useState, type ReactNode } from "react";
import { useI18n } from "@/lib/i18n";
import { ConnectorLogo } from "@/modules/admin/connectors/ConnectorLogo";
import { getAssetKindMeta } from "@/modules/workspace/assetKindMeta";
import type { RowOrigin, RowOriginCell } from "./rowOriginApi";
import { cellText, heldTableText, untracedText } from "./trailText";
import type { TrailEnd } from "./trailModel";
import { focusedCells, type TrailColumns } from "./trailColumns";

const LINK_CLASS =
  "rounded-sm hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";

/** A link out of the trail; every place on it opens in a new tab. */
export function TrailLink({
  href,
  className = "",
  label,
  children,
}: {
  href: string;
  className?: string;
  label?: string;
  children: ReactNode;
}) {
  return (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      aria-label={label}
      className={`${LINK_CLASS} ${className}`}
    >
      {children}
    </a>
  );
}

/** A cell's value, linked to the cell when it has somewhere to open. */
export function CellLink({
  cell,
  href,
  className = "",
  children,
}: {
  cell: RowOriginCell;
  href: string | null | undefined;
  className?: string;
  children: ReactNode;
}) {
  const { t: i18nT } = useI18n();
  if (!href) return <span className={className}>{children}</span>;
  return (
    <TrailLink
      href={href}
      className={className}
      label={i18nT("Open source cell {value0}", {
        value0: cell.address ?? cell.column,
      })}
    >
      {children}
    </TrailLink>
  );
}

/** A disclosure whose contents are built only once it is opened. */
export function LazyDetails({
  summary,
  children,
  defaultOpen = false,
}: {
  summary: ReactNode;
  children: () => ReactNode;
  /** Start open, rendering the children at once. */
  defaultOpen?: boolean;
}) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <details
      open={defaultOpen || undefined}
      className="text-xs"
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary className="cursor-pointer text-muted-foreground hover:text-foreground">
        {summary}
      </summary>
      {open ? children() : null}
    </details>
  );
}

/** The value's line through the trail's left column, flowing down toward the value. */
function TrailLine({ arrow = false }: { arrow?: boolean }) {
  return (
    <>
      <span className="relative w-0.5 flex-1 bg-muted-foreground/40">
        <span className="source-trail-flow absolute inset-0" />
      </span>
      {arrow ? (
        <svg
          width="8"
          height="6"
          viewBox="0 0 8 6"
          className="shrink-0 text-muted-foreground"
        >
          <path d="M0 0h8L4 6z" fill="currentColor" />
        </svg>
      ) : null}
    </>
  );
}

/** The left column of a trail: what sits there, then the line down to the next place. */
function TrailGutter({
  last = false,
  arrow = false,
  children,
}: {
  last?: boolean;
  /** End the line in an arrowhead into the place below. */
  arrow?: boolean;
  children?: ReactNode;
}) {
  return (
    <div aria-hidden className="flex w-7 shrink-0 flex-col items-center">
      {children}
      {last ? null : <TrailLine arrow={arrow} />}
    </div>
  );
}

/** A place the value sat: its kind's logo on the kind's tint, then what it is and where it opens. */
export function TrailNode({
  kind,
  eyebrow,
  title,
  href,
  detail,
  children,
  last = false,
  testId,
  connectorType,
}: {
  /** An asset kind; its logo and accent come from the asset kind metadata. */
  kind: string;
  /** For a connection: the registered source it reads, shown as its brand logo. */
  connectorType?: string | null;
  eyebrow: ReactNode;
  title: ReactNode;
  href?: string | null;
  detail?: ReactNode;
  children?: ReactNode;
  /** The value at the bottom of the trail has no line below it. */
  last?: boolean;
  testId?: string;
}) {
  const meta = getAssetKindMeta(kind);
  const heading = (
    <span className="flex min-w-0 items-center gap-1.5">
      <span className="min-w-0 break-words text-sm font-medium text-foreground">
        {title}
      </span>
      {href ? (
        <IconExternalLink
          size={13}
          aria-hidden
          className="shrink-0 text-muted-foreground"
        />
      ) : null}
    </span>
  );
  return (
    <li className="flex list-none gap-3" data-testid={testId}>
      <TrailGutter last={last}>
        <span
          className={`mb-1 flex h-7 w-7 shrink-0 items-center justify-center rounded-md ring-1 ring-border ${meta.accentBgClass}`}
        >
          {kind === "connector" && connectorType ? (
            <ConnectorLogo connectorType={connectorType} size={18} />
          ) : (
            <meta.Icon size={18} aria-hidden />
          )}
        </span>
      </TrailGutter>
      <div className={`min-w-0 flex-1 pt-0.5 ${last ? "" : "pb-2"}`}>
        <span className="block text-caption uppercase tracking-wide text-muted-foreground">
          {eyebrow}
        </span>
        {href ? (
          <TrailLink href={href} className="block">
            {heading}
          </TrailLink>
        ) : (
          heading
        )}
        {detail ? (
          <span className="block break-words text-xs text-muted-foreground">
            {detail}
          </span>
        ) : null}
        {children}
      </div>
    </li>
  );
}

/**
 * A stretch of line between places, carrying the step that moved the value
 * along it or a note on where the trail stops. Without children it is only the line.
 */
export function TrailEdge({
  children,
  arrow = true,
  testId,
}: {
  children?: ReactNode;
  /** Point into the place below; a note above the first row has none. */
  arrow?: boolean;
  testId?: string;
}) {
  return (
    <li className="flex list-none gap-3" data-testid={testId}>
      <TrailGutter arrow={arrow} />
      <div className={`min-w-0 flex-1 ${children ? "py-2" : "h-4"}`}>
        {children}
      </div>
    </li>
  );
}

/**
 * The name of a step, sitting on the line as full lineage labels an edge.
 * It reaches back over the gutter so its logo rests on the line.
 */
export function EdgeLabel({ children }: { children: ReactNode }) {
  return (
    <span className="relative -ml-9 inline-flex max-w-full items-center gap-1.5 rounded border border-border bg-background px-1.5 py-0.5 text-caption font-medium leading-4 text-foreground shadow-sm">
      {children}
    </span>
  );
}

/** The cells of a row that hold the value as chips, then every cell on request. */
export function RowCells({
  cells,
  texts,
  focus,
  cellHref,
}: {
  cells: RowOriginCell[];
  texts: ReadonlySet<string>;
  focus?: TrailColumns;
  cellHref?: (column: string) => string | null;
}) {
  const { t: i18nT } = useI18n();
  const matched = focusedCells(cells, focus, texts);
  const chosen = new Set(matched);
  return (
    <div className="mt-1.5 space-y-1">
      {matched.length ? (
        <>
          <p className="text-caption text-muted-foreground">
            {focus?.recorded
              ? i18nT("Columns used")
              : i18nT("Matching value · column lineage not recorded")}
          </p>
          <div className="flex flex-wrap gap-1.5">
            {matched.map((cell) => (
              <CellLink
                key={cell.column}
                cell={cell}
                href={cellHref?.(cell.column) ?? cell.url}
                className="inline-flex max-w-full items-baseline gap-1.5 rounded-sm border selection-tint px-1.5 py-0.5 text-xs"
              >
                <span className="shrink-0 text-muted-foreground">
                  {cell.column}
                </span>
                <span className="min-w-0 break-words font-medium text-foreground">
                  {cellText(cell.value, i18nT)}
                </span>
              </CellLink>
            ))}
          </div>
        </>
      ) : null}
      {cells.length > matched.length ? (
        <LazyDetails
          summary={i18nT(
            "{count, plural, one {Show # cell} other {Show all # cells}}",
            { count: cells.length },
          )}
        >
          {() => (
            <dl className="mt-1 grid max-h-80 grid-cols-[minmax(0,10rem)_minmax(0,1fr)] gap-x-3 gap-y-0.5 overflow-auto">
              {cells.map((cell) => {
                const tone = chosen.has(cell)
                  ? "font-medium text-foreground"
                  : "";
                return (
                  <CellLine
                    key={cell.column}
                    cell={cell}
                    tone={tone}
                    href={cellHref?.(cell.column) ?? cell.url}
                  />
                );
              })}
            </dl>
          )}
        </LazyDetails>
      ) : null}
    </div>
  );
}

function CellLine({
  cell,
  tone,
  href,
}: {
  cell: RowOriginCell;
  tone: string;
  href: string | null | undefined;
}) {
  const { t: i18nT } = useI18n();
  return (
    <>
      <dt className={`break-words text-muted-foreground ${tone}`}>
        {cell.address ? (
          <span className="mr-1.5 font-mono text-caption">{cell.address}</span>
        ) : null}
        {cell.column}
      </dt>
      <dd className={`min-w-0 break-words ${tone || "text-foreground"}`}>
        <CellLink cell={cell} href={href}>
          {cellText(cell.value, i18nT)}
        </CellLink>
      </dd>
    </>
  );
}

/** The last line of a trail that stops before reaching a spreadsheet. */
export function TrailEndNote({
  end,
  origin,
  onOpen,
  onLoadMore,
  loadingMore,
  held,
}: {
  end: TrailEnd;
  origin: RowOrigin | null;
  onOpen: (hopKey: string) => void;
  onLoadMore: (hopKey: string) => void;
  loadingMore: boolean;
  /** Tables hidden until someone confirms a sheet change. */
  held: ReadonlySet<string>;
}) {
  const { t: i18nT } = useI18n();
  const button =
    "rounded-sm text-xs font-medium text-primary hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";
  const note = (text: ReactNode) => (
    <p className="text-xs text-muted-foreground">{text}</p>
  );
  switch (end.kind) {
    case "sheet":
      return null;
    case "loading":
      return note(i18nT("Reading the row..."));
    case "error":
      if (held.has(end.tableId)) return note(heldTableText(i18nT));
      return note(
        end.missing
          ? i18nT(
              "Lodge cannot open the version of this table that held the row. It may have been removed, or you may not have access to it.",
            )
          : end.message,
      );
    case "not_found":
      return note(
        i18nT("This row is no longer in the table version Lodge read it from."),
      );
    case "untraced":
      return note(untracedText(end.reason, i18nT));
    case "not_recorded":
      if (!origin?.producer)
        return note(
          i18nT("This table was uploaded, so this is where the value starts."),
        );
      if (origin.producer.kind === "transform") {
        return note(
          i18nT(
            "This table was written before Lodge recorded source rows. Run {value0} again to record them.",
            {
              value0: origin.producer.name ?? i18nT("its transform"),
            },
          ),
        );
      }
      if (origin.producer.kind === "connector") {
        return note(
          i18nT("Synced by {value0}. This is where the value starts.", {
            value0: origin.producer.name ?? "",
          }),
        );
      }
      return note(
        i18nT(
          "The pipeline step that wrote this table does not record source rows.",
        ),
      );
    case "no_named_rows":
      return (
        <>
          {end.withheld > 0
            ? note(i18nT("The source rows are in tables you cannot open."))
            : null}
          {end.unnamed > 0 || end.withheld === 0
            ? note(
                i18nT(
                  "{count, plural, one {# input row has no id, so it cannot be named.} other {# input rows have no id, so they cannot be named.}}",
                  { count: end.unnamed },
                ),
              )
            : null}
        </>
      );
    case "folded":
      return (
        <div>
          <button
            type="button"
            className={button}
            onClick={() => onOpen(end.hopKey)}
          >
            {i18nT(
              "{count, plural, one {+# source row} other {+# source rows}}",
              { count: end.count },
            )}
          </button>
        </div>
      );
    case "more":
      return (
        <div>
          <button
            type="button"
            className={button}
            disabled={loadingMore}
            onClick={() => onLoadMore(end.hopKey)}
          >
            {loadingMore
              ? i18nT("Loading...")
              : i18nT(
                  "{count, plural, one {Show # more source row} other {Show # more source rows}}",
                  {
                    count: end.remaining,
                  },
                )}
          </button>
        </div>
      );
    case "cycle":
      return note(i18nT("This row is built from a row already on this trail."));
    case "too_deep":
      return note(
        i18nT(
          "This trail passes through more steps than Lodge follows at once.",
        ),
      );
  }
}
