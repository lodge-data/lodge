import { cn } from "@/lib/utils";
import { ROW_HEIGHT, useDensity, type Density } from "./density-context";
import { Skeleton } from "./skeleton";

/** Stable pseudo-random widths so skeleton text does not look like a ruler. */
function width(index: number) {
  return `${30 + ((index * 17) % 35)}%`;
}

/** Placeholder rows for a list that is loading. */
export function SkeletonRows({
  label,
  count = 12,
  density,
}: {
  /** Announced once for the whole skeleton, such as "Loading Library". */
  label: string;
  count?: number;
  density?: Density;
}) {
  const resolved = useDensity(density);
  return (
    <div role="status" aria-label={label}>
      {Array.from({ length: count }, (_, index) => (
        <div
          key={index}
          className={cn(
            "flex items-center gap-3 border-b border-border/60 px-4",
            ROW_HEIGHT[resolved],
          )}
        >
          <Skeleton className="size-5 rounded" />
          <div style={{ width: width(index) }}>
            <Skeleton className="h-3 rounded" />
          </div>
        </div>
      ))}
    </div>
  );
}

/** Placeholder cards for a grid that is loading. */
export function SkeletonCards({
  label,
  count = 8,
}: {
  label: string;
  count?: number;
}) {
  return (
    <div
      role="status"
      aria-label={label}
      className="grid grid-cols-[repeat(auto-fill,minmax(220px,1fr))] gap-3 p-3"
    >
      {Array.from({ length: count }, (_, index) => (
        <Skeleton key={index} className="h-52 rounded-xl bg-muted/70" />
      ))}
    </div>
  );
}

/** Placeholder for a list pane beside a detail column. */
export function SkeletonDetail({ label }: { label: string }) {
  return (
    <div
      role="status"
      aria-label={label}
      className="flex min-h-0 flex-1 overflow-hidden"
    >
      <div className="w-64 shrink-0 space-y-2 border-r bg-surface-sunken p-3">
        {Array.from({ length: 6 }, (_, row) => (
          <Skeleton key={row} className="h-7 w-full rounded-full" />
        ))}
      </div>
      <div className="flex-1 space-y-3 px-6 py-5">
        <Skeleton className="h-6 w-56" />
        <Skeleton className="h-4 w-96" />
        <Skeleton className="h-40 w-full max-w-4xl rounded-xl" />
      </div>
    </div>
  );
}
