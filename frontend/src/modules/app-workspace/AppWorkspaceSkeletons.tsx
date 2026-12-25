import { Skeleton } from "@/components/ui/skeleton";
import { useI18n } from "@/lib/i18n";

/**
 * Loading placeholders for the React app workspace.
 *
 * Two waits stack here and they are not the same wait, so they get different
 * shapes: fetching the workspace record leaves the whole workbench unknown,
 * while starting the IDE session leaves the toolbar already painted and only
 * the editor pane outstanding. Drawing the toolbar in the first case means the
 * chrome does not appear to pop in once the record lands.
 */

/** Indent depth and width for each faked line of source. */
const CODE_LINES: readonly (readonly [indent: string, width: string])[] = [
  ["pl-0", "w-[42%]"],
  ["pl-0", "w-[58%]"],
  ["pl-0", "w-[30%]"],
  ["pl-4", "w-[64%]"],
  ["pl-4", "w-[48%]"],
  ["pl-8", "w-[70%]"],
  ["pl-8", "w-[55%]"],
  ["pl-8", "w-[38%]"],
  ["pl-4", "w-[26%]"],
  ["pl-4", "w-[61%]"],
  ["pl-8", "w-[45%]"],
  ["pl-8", "w-[67%]"],
  ["pl-4", "w-[22%]"],
  ["pl-0", "w-[34%]"],
] as const;

/** File names in the fake explorer gutter, widened to look like a real tree. */
const FILE_ROWS = ["w-24", "w-20", "w-28", "w-16", "w-24", "w-12"] as const;

/**
 * The editor pane on its own: a file gutter, a line-number rail, and indented
 * source. Used both inside the full-workbench skeleton and on its own while
 * the IDE session is still starting.
 */
export function AppEditorSkeleton({
  label,
}: {
  /**
   * Accessible announcement for this wait. Omit when nesting inside another
   * skeleton that already owns the live region -- two `role="status"` nodes
   * would announce the same wait twice.
   */
  label?: string;
}) {
  return (
    <div
      role={label ? "status" : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
      data-testid="app-editor-skeleton"
      className="flex h-full min-h-0 min-w-0 bg-background"
    >
      <div className="hidden w-44 shrink-0 flex-col gap-2 border-r border-border p-3 sm:flex">
        <Skeleton className="h-2.5 w-16 bg-muted/70" />
        <div className="mt-1 space-y-2.5">
          {FILE_ROWS.map((width, index) => (
            <div
              key={index}
              className={`flex items-center gap-2 ${index > 1 && index < 5 ? "pl-3" : ""}`}
            >
              <Skeleton className="size-3 shrink-0 rounded-[2px]" />
              <Skeleton className={`h-2.5 ${width}`} />
            </div>
          ))}
        </div>
      </div>
      <div className="flex min-h-0 min-w-0 flex-1 gap-3 p-3">
        <div className="hidden shrink-0 space-y-2.5 pt-px sm:block">
          {CODE_LINES.map((_, index) => (
            <Skeleton key={index} className="h-2.5 w-5 bg-muted/60" />
          ))}
        </div>
        <div className="min-w-0 flex-1 space-y-2.5">
          {CODE_LINES.map(([indent, width], index) => (
            <div key={index} className={indent}>
              <Skeleton className={`h-2.5 ${width}`} />
            </div>
          ))}
        </div>
      </div>
      {label ? <span className="sr-only">{label}</span> : null}
    </div>
  );
}

/**
 * The whole workbench: toolbar chrome plus the editor pane, for the window
 * before the workspace record has been fetched and nothing is known yet.
 */
export function AppWorkspaceLoadingSkeleton() {
  const { t: i18nT } = useI18n();
  return (
    <div
      role="status"
      aria-label={i18nT("Loading React app")}
      data-testid="app-workspace-loading-skeleton"
      className="flex h-full min-h-0 min-w-0 flex-col bg-background"
    >
      <div className="flex h-8 shrink-0 items-center gap-1.5 border-b border-border px-1.5">
        <div className="min-w-0 flex-1" />
        <Skeleton className="h-2.5 w-12" />
        <Skeleton className="size-5 rounded" />
        <Skeleton className="size-5 rounded" />
        <Skeleton className="ml-0.5 h-5 w-14 rounded" />
      </div>
      <div className="min-h-0 flex-1">
        <AppEditorSkeleton />
      </div>
      <span className="sr-only">{i18nT("Loading React app")}</span>
    </div>
  );
}
