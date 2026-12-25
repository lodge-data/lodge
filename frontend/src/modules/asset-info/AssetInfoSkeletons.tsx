import { cn } from "@/lib/utils";
import { defineSourceText } from "@/lib/i18n";

interface LoadingSectionSkeletonSpec {
  className?: string;
  titleWidth?: string;
  rows?: number;
  variant?: "facts" | "timeline" | "preview" | "profile" | "schema";
}

const DEFAULT_LOADING_SECTIONS: LoadingSectionSkeletonSpec[] = [
  { titleWidth: "w-20", rows: 4, variant: "facts" },
  { titleWidth: "w-28", rows: 4 },
  {
    className: "xl:col-span-2",
    titleWidth: "w-36",
    rows: 5,
    variant: "preview",
  },
  {
    className: "xl:col-span-2",
    titleWidth: "w-32",
    rows: 3,
    variant: "timeline",
  },
];

export function LoadingView({
  label = defineSourceText("Loading asset details"),
  titleWidth = "w-56",
  subtitleWidth = "w-48",
  headerActions = "deferred",
  actionCount = 3,
  sections = DEFAULT_LOADING_SECTIONS,
}: {
  label?: string;
  titleWidth?: string;
  subtitleWidth?: string;
  headerActions?: "deferred" | "actions" | "none";
  actionCount?: number;
  sections?: LoadingSectionSkeletonSpec[];
}) {
  return (
    <div
      className="flex h-full flex-col bg-background"
      role="status"
      aria-busy="true"
      aria-live="polite"
      data-testid="asset-info-loading-view"
    >
      <header className="border-b bg-background/95">
        <div className="mx-auto flex min-h-10 w-full max-w-[1600px] items-center gap-1.5 px-2 py-1 sm:px-3">
          <SkeletonBlock className="size-7 rounded-sm" />
          <AssetInfoLoadingTitle
            label={label}
            titleWidth={titleWidth}
            subtitleWidth={subtitleWidth}
          />
          <div className="hidden shrink-0 items-center gap-1.5 lg:flex">
            <SkeletonBlock className="h-2.5 w-14" />
            <SkeletonBlock className="h-2.5 w-10" />
          </div>
          {headerActions === "deferred" ? (
            <AssetInfoDeferredActionSkeleton />
          ) : headerActions === "actions" ? (
            <AssetInfoActionSkeleton count={actionCount} primaryWidth="w-20" />
          ) : null}
        </div>
      </header>
      <div className="flex-1 overflow-auto">
        <div className="mx-auto grid w-full max-w-[1600px] grid-cols-1 gap-x-5 gap-y-3 px-3 py-3 sm:px-5 xl:grid-cols-2 lg:px-6">
          {sections.map((section, index) => (
            <AssetInfoSectionSkeleton
              key={`${section.titleWidth ?? "section"}-${index}`}
              className={section.className}
              titleWidth={section.titleWidth}
              rows={section.rows}
              variant={section.variant}
            />
          ))}
        </div>
      </div>
    </div>
  );
}

/** The header's title while an asset's record loads. */
export function AssetInfoLoadingTitle({
  label,
  titleWidth,
  subtitleWidth,
}: {
  label: string;
  titleWidth: string;
  subtitleWidth: string;
}) {
  return (
    <div className="flex min-w-0 flex-1 items-center gap-1.5">
      <SkeletonBlock
        className={cn("h-4 max-w-[48vw] rounded-[3px]", titleWidth)}
      />
      {/* The one place the wait says what it is. A row of grey bars
          with no words reads as a broken page. */}
      <span
        title={label}
        className={cn(
          "hidden truncate text-xs text-muted-foreground xl:block",
          subtitleWidth,
        )}
      >
        {label}
      </span>
    </div>
  );
}

export function AssetInfoDeferredActionSkeleton() {
  return (
    <div
      className="flex shrink-0 items-center gap-1"
      aria-hidden="true"
      data-testid="asset-info-deferred-action-skeleton"
    >
      <SkeletonBlock className="size-8 rounded-md shadow-sm" />
    </div>
  );
}

export function AssetInfoActionSkeleton({
  count = 3,
  primaryWidth = "w-24",
}: {
  count?: number;
  primaryWidth?: string;
}) {
  return (
    <div
      className="flex shrink-0 items-center gap-1"
      aria-hidden="true"
      data-testid="asset-info-action-skeleton"
    >
      {Array.from({ length: count }).map((_, index) => (
        <SkeletonBlock
          key={index}
          className={cn(
            "h-8 rounded-md",
            index === 0 ? primaryWidth : "w-8",
            index > 2 && "hidden sm:block",
          )}
        />
      ))}
    </div>
  );
}

export function AssetInfoSectionSkeleton({
  className,
  titleWidth = "w-24",
  rows = 3,
  variant,
}: {
  className?: string;
  titleWidth?: string;
  rows?: number;
  variant?: LoadingSectionSkeletonSpec["variant"];
}) {
  return (
    <section
      className={cn(
        "min-w-0 border-t border-border/80 pt-1.5",
        variant === "preview" && "min-h-[10rem]",
        variant === "profile" && "min-h-[10rem]",
        variant === "schema" && "min-h-[12rem]",
        variant === "timeline" && "min-h-[8rem]",
        className,
      )}
      aria-hidden="true"
    >
      <div className="mb-2 flex min-h-5 items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-1.5">
          <SkeletonBlock className="size-2.5 rounded-full border-transparent" />
          <SkeletonBlock className={cn("h-3.5", titleWidth)} />
        </div>
        <div className="flex shrink-0 items-center gap-1">
          <SkeletonBlock className="h-7 w-7 rounded-sm" />
          <SkeletonBlock className="hidden h-7 w-7 rounded-sm sm:block" />
        </div>
      </div>
      <div className="min-w-0 max-h-[min(32rem,65vh)] overflow-hidden pr-1">
        {variant === "profile" ? (
          <ProfileSkeleton />
        ) : variant === "schema" ? (
          <SchemaSkeleton rows={rows} />
        ) : variant === "preview" ? (
          <PreviewSkeleton rows={rows} />
        ) : variant === "timeline" ? (
          <TimelineSkeleton rows={rows} />
        ) : (
          <FieldSkeleton rows={rows} compact={variant === "facts"} />
        )}
      </div>
    </section>
  );
}

export function AssetInfoToolSkeleton({
  rows = 4,
  compact = false,
}: {
  rows?: number;
  compact?: boolean;
}) {
  return (
    <div className={cn("grid gap-2", compact ? "p-1" : "p-2.5")}>
      <FieldSkeleton rows={rows} compact />
    </div>
  );
}

function FieldSkeleton({
  rows,
  compact = false,
}: {
  rows: number;
  compact?: boolean;
}) {
  return (
    <div className={cn("grid", compact ? "gap-1.5" : "gap-2")}>
      {Array.from({ length: rows }).map((_, index) => (
        <div
          key={index}
          className="grid grid-cols-[minmax(5rem,8rem)_minmax(0,1fr)] items-center gap-3"
        >
          <SkeletonBlock className={cn("h-3", index % 2 ? "w-14" : "w-20")} />
          <SkeletonBlock
            className={cn(
              "h-3",
              index % 3 === 0 ? "w-11/12" : index % 3 === 1 ? "w-2/3" : "w-5/6",
            )}
          />
        </div>
      ))}
    </div>
  );
}

function PreviewSkeleton({ rows }: { rows: number }) {
  return (
    <div className="grid gap-2">
      <div className="overflow-hidden rounded-md border border-border/60 bg-background">
        <div className="flex items-center gap-1.5 border-b border-border/70 px-2 py-1.5">
          <SkeletonBlock className="h-2.5 w-14" />
          <SkeletonBlock className="h-2.5 w-10" />
          <SkeletonBlock className="ml-auto h-2.5 w-16" />
        </div>
        <div className="grid gap-1.5 p-2">
          <div className="grid grid-cols-[minmax(0,1fr)_5rem] gap-2">
            <div className="grid gap-1.5">
              <SkeletonBlock className="h-4 w-5/6" />
              <SkeletonBlock className="h-4 w-2/3" />
            </div>
            <div className="grid grid-cols-3 gap-1">
              <SkeletonBlock className="h-8 rounded-sm" />
              <SkeletonBlock className="h-8 rounded-sm" />
              <SkeletonBlock className="h-8 rounded-sm" />
            </div>
          </div>
          <SkeletonBlock className="h-16 w-full rounded-sm" />
        </div>
      </div>
      <FieldSkeleton rows={Math.max(1, rows - 2)} compact />
    </div>
  );
}

function ProfileSkeleton() {
  return (
    <div className="grid gap-3">
      <div className="grid grid-cols-[4rem_minmax(0,1fr)] gap-3">
        <SkeletonBlock className="size-16 rounded-lg" />
        <div className="grid content-start gap-2">
          <SkeletonBlock className="h-4 w-2/3 rounded-[3px]" />
          <SkeletonBlock className="h-3 w-full rounded-[3px]" />
          <SkeletonBlock className="h-3 w-5/6 rounded-[3px]" />
          <div className="mt-1 flex min-w-0 gap-1.5">
            <SkeletonBlock className="h-5 w-16 rounded-full" />
            <SkeletonBlock className="h-5 w-20 rounded-full" />
            <SkeletonBlock className="hidden h-5 w-14 rounded-full sm:block" />
          </div>
        </div>
      </div>
      <div className="grid gap-2 sm:grid-cols-3">
        {[0, 1, 2].map((index) => (
          <div
            key={index}
            className="rounded-md border border-border/60 bg-muted/20 p-2"
          >
            <SkeletonBlock className="mb-2 h-2.5 w-14 rounded-full" />
            <SkeletonBlock className="h-5 w-12 rounded-[3px]" />
          </div>
        ))}
      </div>
    </div>
  );
}

function SchemaSkeleton({ rows }: { rows: number }) {
  const visibleRows = Math.max(3, rows);
  return (
    <div className="grid gap-2">
      <div className="flex items-center justify-between gap-2">
        <SkeletonBlock className="h-3 w-40" />
        <SkeletonBlock className="h-7 w-20 rounded-sm" />
      </div>
      <div className="overflow-hidden rounded-md border border-border/60 bg-background">
        <div className="grid grid-cols-[minmax(0,1fr)_7rem] border-b border-border/70 bg-muted/20">
          <div className="px-3 py-2">
            <SkeletonBlock className="h-2.5 w-16" />
          </div>
          <div className="px-3 py-2">
            <SkeletonBlock className="h-2.5 w-10" />
          </div>
        </div>
        <div className="grid">
          {Array.from({ length: visibleRows }).map((_, index) => (
            <div
              key={index}
              className="grid grid-cols-[minmax(0,1fr)_7rem] border-b border-border/50 last:border-b-0"
            >
              <div className="px-3 py-2">
                <SkeletonBlock
                  className={cn("h-3", index % 2 ? "w-2/3" : "w-5/6")}
                />
              </div>
              <div className="px-3 py-2">
                <SkeletonBlock
                  className={cn("h-3", index % 3 === 0 ? "w-10" : "w-14")}
                />
              </div>
            </div>
          ))}
        </div>
      </div>
      <FieldSkeleton rows={2} compact />
    </div>
  );
}

function TimelineSkeleton({ rows }: { rows: number }) {
  return (
    <div className="grid gap-2">
      {Array.from({ length: rows }).map((_, index) => (
        <div key={index} className="grid grid-cols-[1rem_minmax(0,1fr)] gap-2">
          <SkeletonBlock className="mt-0.5 size-2.5 rounded-full" />
          <div className="grid gap-1.5">
            <SkeletonBlock
              className={cn("h-3", index % 2 ? "w-1/2" : "w-2/3")}
            />
            <SkeletonBlock
              className={cn("h-2.5", index % 2 ? "w-2/3" : "w-5/6")}
            />
          </div>
        </div>
      ))}
    </div>
  );
}

function SkeletonBlock({ className }: { className?: string }) {
  return (
    <div
      className={cn(
        "relative overflow-hidden rounded-sm border border-border/50 bg-gradient-to-r from-muted/80 via-muted to-muted/80 shadow-[inset_0_1px_0_rgba(255,255,255,0.32)]",
        "before:absolute before:inset-y-0 before:-left-1/2 before:w-1/2 before:animate-[shimmer_1.4s_ease-in-out_infinite] before:bg-gradient-to-r before:from-transparent before:via-background/55 before:to-transparent motion-reduce:before:hidden",
        className,
      )}
    />
  );
}
