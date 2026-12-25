import { Skeleton } from "@/components/ui/skeleton";
import type { ModelStudioTab } from "./modelStudioTabs";

/** Keep the workbench layout visible while its content is being read. */
export function ModelStudioSkeleton({ tab, label }: { tab: ModelStudioTab; label: string }) {
  const editor = tab === "code";
  const card = tab === "cards";
  return (
    <div role="status" aria-label={label} aria-busy="true" data-testid="model-studio-skeleton" className="flex h-full w-full min-h-0 min-w-0 flex-col overflow-hidden">
      <span className="sr-only">{label}</span>
      <div aria-hidden="true" className="flex h-8 shrink-0 items-center gap-2 border-b px-3">
        <Skeleton className="h-3 w-28" />
        <Skeleton className="ml-auto h-5 w-16" />
      </div>
      {editor ? (
        <div aria-hidden="true" className="flex min-h-0 flex-1">
          <div className="hidden w-36 shrink-0 space-y-4 border-r p-3 sm:block">
            <Skeleton className="h-3 w-20" /><Skeleton className="h-3 w-24" /><Skeleton className="h-3 w-16" />
          </div>
          <div className="min-w-0 flex-1 space-y-3 p-4">
            {["w-2/5", "w-2/3", "w-1/2", "w-4/5", "w-3/5", "w-2/5", "w-3/4", "w-1/2"].map((width, index) => (
              <Skeleton key={index} className={`h-3 ${width}`} />
            ))}
          </div>
        </div>
      ) : card ? (
        <div aria-hidden="true" className="space-y-4 p-4">
          <Skeleton className="h-5 w-56 max-w-full" />
          <Skeleton className="h-3 w-4/5" /><Skeleton className="h-3 w-2/3" />
          <Skeleton className="mt-6 h-4 w-28" /><Skeleton className="h-3 w-3/4" />
          <Skeleton className="h-3 w-1/2" />
        </div>
      ) : (
        <div aria-hidden="true" className="overflow-hidden">
          {Array.from({ length: 8 }, (_, index) => (
            <div key={index} className="flex h-11 items-center gap-5 border-b px-3">
              <Skeleton className="h-3 w-1/3" /><Skeleton className="h-3 w-1/6" />
              <Skeleton className="hidden h-3 w-1/6 sm:block" /><Skeleton className="ml-auto h-3 w-12" />
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
