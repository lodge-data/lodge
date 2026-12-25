import { Skeleton } from "@/components/ui/skeleton";
import { useI18n } from "@/lib/i18n";

const COLUMNS = 8;
const ROWS = 14;

interface SpreadsheetWorkspaceSkeletonProps {
  includeChrome?: boolean;
}

/** Stable spreadsheet-shaped fallback used while workspace code is loading. */
export function SpreadsheetWorkspaceSkeleton({
  includeChrome = true,
}: SpreadsheetWorkspaceSkeletonProps) {
  const { t: i18nT } = useI18n();
  return (
    <div
      className="flex h-full min-w-0 flex-col overflow-hidden border border-border/50 bg-background"
      role="status"
      aria-label={i18nT("Loading spreadsheet")}
    >
      {includeChrome ? (
        <>
          <div className="flex h-10 shrink-0 items-center gap-2 border-b px-2">
            <Skeleton className="h-4 w-40" />
            <div className="ml-auto flex gap-1">
              {Array.from({ length: 5 }, (_, index) => (
                <Skeleton key={index} className="h-6 w-6" />
              ))}
            </div>
          </div>
          <div className="flex h-8 shrink-0 items-center gap-2 border-b px-2">
            <Skeleton className="h-5 w-12" />
            <Skeleton className="h-5 flex-1" />
          </div>
        </>
      ) : null}
      <div className="min-h-0 flex-1 overflow-hidden">
        <div className="grid h-7 grid-cols-[3rem_repeat(8,minmax(7rem,1fr))] border-b bg-muted/20">
          {Array.from({ length: COLUMNS + 1 }, (_, index) => (
            <div key={index} className="border-r border-border/60 p-1">
              {index > 0 ? <Skeleton className="h-4 w-10" /> : null}
            </div>
          ))}
        </div>
        {Array.from({ length: ROWS }, (_, row) => (
          <div
            key={row}
            className="grid h-7 grid-cols-[3rem_repeat(8,minmax(7rem,1fr))] border-b"
          >
            {Array.from({ length: COLUMNS + 1 }, (_, column) => (
              <div key={column} className="border-r border-border/60 px-2 py-1">
                <Skeleton className={column === 0 ? "h-4 w-4" : "h-4 w-3/4"} />
              </div>
            ))}
          </div>
        ))}
      </div>
    </div>
  );
}
