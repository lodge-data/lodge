import { useI18n } from "@/lib/i18n";
import { addressColumn } from "@/modules/spreadsheet/a1Notation";
import type { RowOrigin, RowOriginCell } from "./rowOriginApi";
import { cellText } from "./trailText";
import { sheetRowUrl } from "./trailModel";
import { focusedCells, type TrailColumns } from "./trailColumns";
import { CellLink, LazyDetails, TrailLink, TrailNode } from "./SourceTrailSteps";
import { TrailTimestamp } from "./TrailTimestamp";

/**
 * The spreadsheet a synced row was read from, drawn as the sheet looks: the
 * column letters, the row number, and the cells that hold the value selected.
 */
export function SheetOrigin({
  origin,
  texts,
  focus,
}: {
  origin: RowOrigin;
  texts: ReadonlySet<string>;
  focus?: TrailColumns;
}) {
  const { t: i18nT } = useI18n();
  const sheet = origin.sheet!;
  const cells = origin.row?.cells ?? [];
  const matched = focusedCells(cells, focus, texts);
  const selected = new Set(matched);
  const rowUrl = sheetRowUrl(sheet.tab_url, sheet.row);
  const tabUrl = sheet.tab_url ?? sheet.file_url;
  const rowText = sheet.row
    ? i18nT("Row {value0}", { value0: sheet.row })
    : i18nT("Row not recorded");
  const tabText = sheet.tab ? i18nT("Tab {value0}", { value0: sheet.tab }) : null;
  return (
    <TrailNode
      kind="spreadsheet_workspace"
      eyebrow={
        sheet.connector?.type === "google_drive"
          ? i18nT("Google Sheet")
          : sheet.connector?.type === "http_dataset"
            ? i18nT("Downloaded file")
            : i18nT("Spreadsheet")
      }
      title={sheet.file_name || i18nT("Untitled spreadsheet")}
      href={sheet.file_url}
      detail={
        <>
          {tabText && tabUrl ? (
            <TrailLink href={tabUrl}>{tabText}</TrailLink>
          ) : (
            tabText
          )}
          {tabText ? " · " : null}
          {rowText}
        </>
      }
      testId="source-trail-sheet"
    >
      <div className="mt-2 space-y-1.5" data-testid="source-trail-sheet-row">
        {matched.length ? (
          <SheetRowGrid row={sheet.row} cells={matched} selected={selected} />
        ) : rowUrl ? (
          <TrailLink href={rowUrl} className="text-xs font-medium text-primary">
            {i18nT("Open {value0} in the spreadsheet", { value0: rowText })}
          </TrailLink>
        ) : null}
        <SheetGaps origin={origin} />
        {cells.length > matched.length ? (
          <LazyDetails
            summary={i18nT(
              "{count, plural, one {Show # cell} other {Show all # cells}}",
              { count: cells.length },
            )}
          >
            {() => (
              <div className="mt-1">
                <SheetRowGrid row={sheet.row} cells={cells} selected={selected} />
              </div>
            )}
          </LazyDetails>
        ) : null}
      </div>
      <div className="mt-2">
        <TrailTimestamp
          label={i18nT("Connection last checked")}
          value={sheet.connector?.last_sync_at}
        />
        <TrailTimestamp
          label={i18nT("Source file synced")}
          value={sheet.source_synced_at}
        />
        <TrailTimestamp
          label={i18nT("This version saved")}
          value={origin.committed_at}
        />
        {sheet.connector?.status === "error" ? (
          <p className="text-xs text-destructive">
            {i18nT("Latest source refresh failed")}
          </p>
        ) : null}
      </div>
    </TrailNode>
  );
}

/** One spreadsheet row: column letters over column names, the row number beside the cells. */
function SheetRowGrid({
  row,
  cells,
  selected,
}: {
  row: number | null;
  cells: readonly RowOriginCell[];
  selected: ReadonlySet<RowOriginCell>;
}) {
  const { t: i18nT } = useI18n();
  const head =
    "border-b border-l border-border bg-muted/60 px-2 py-0.5 text-left font-normal";
  return (
    <div className="max-h-80 w-fit max-w-full overflow-auto rounded-sm border border-border">
      <table className="border-collapse text-xs">
        <thead>
          <tr>
            <th
              aria-label={i18nT("Row")}
              className="w-9 border-b border-border bg-muted/60"
            />
            {cells.map((cell) => (
              <th
                key={cell.column}
                className={`${head} text-center font-mono text-caption text-muted-foreground`}
              >
                {addressColumn(cell.address) ?? ""}
              </th>
            ))}
          </tr>
          <tr>
            <th className="border-b border-border bg-muted/60" />
            {cells.map((cell) => (
              <th
                key={cell.column}
                scope="col"
                className={`${head} font-medium text-foreground`}
              >
                {cell.column}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          <tr>
            <th
              scope="row"
              className="bg-muted/60 px-2 py-1 text-center font-mono text-caption font-normal text-muted-foreground"
            >
              {row ?? ""}
            </th>
            {cells.map((cell) => {
              const isSelected = selected.has(cell);
              return (
                <td
                  key={cell.column}
                  className={`border-l border-border align-top ${
                    isSelected ? "bg-blue-500/10 ring-2 ring-inset ring-blue-600" : ""
                  }`}
                >
                  <CellLink
                    cell={cell}
                    href={cell.url}
                    className={`block w-max max-w-64 break-words px-2 py-1 ${
                      isSelected ? "font-medium text-foreground" : "text-muted-foreground"
                    }`}
                  >
                    {cellText(cell.value, i18nT)}
                  </CellLink>
                </td>
              );
            })}
          </tr>
        </tbody>
      </table>
    </div>
  );
}

/** Says plainly which part of a sheet location Lodge does not have. */
function SheetGaps({ origin }: { origin: RowOrigin }) {
  const { t: i18nT } = useI18n();
  const sheet = origin.sheet!;
  let text: string | null = null;
  if (sheet.extraction_complete === false) {
    text = i18nT(
      "The source file changed, but extraction has not completed. This trail uses its saved version.",
    );
  } else if (sheet.in_latest_sync === false) {
    text = i18nT(
      "This tab is absent from the latest sync. This trail uses its saved version.",
    );
  } else if (!sheet.position_recorded) {
    text = i18nT("The spreadsheet position was not recorded for this version.");
  } else if (sheet.file_url && sheet.tab_id === null) {
    text = i18nT(
      "The tab id was not recorded, so the link opens the spreadsheet, not this tab.",
    );
  }
  return text ? <p className="text-xs text-muted-foreground">{text}</p> : null;
}
