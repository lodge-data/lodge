import { IconX } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";
import { useI18n } from "@/lib/i18n";

export function LoadingIndicator() {
  const { t: i18nT } = useI18n();
  return (
    <span
      className="inline-flex shrink-0 items-center gap-1 text-caption uppercase tracking-wide text-muted-foreground"
      role="status"
      aria-label={i18nT("Loading details")}
    >
      <span className="h-3 w-3 animate-spin rounded-full border-2 border-muted-foreground border-t-transparent" />
      {i18nT("Loading")}
    </span>
  );
}

export function CloseButton({ onClose }: { onClose: () => void }) {
  const { t: i18nT } = useI18n();
  return (
    <Button
      type="button"
      variant="ghost"
      size="icon-xs"
      onClick={onClose}
      aria-label={i18nT("Close details")}
      className="shrink-0"
    >
      <IconX className="size-3.5" />
    </Button>
  );
}

export function Section({
  title,
  action,
  children,
  className,
  testId,
}: {
  title: string;
  action?: React.ReactNode;
  children: React.ReactNode;
  className?: string;
  testId?: string;
}) {
  return (
    <section className={cn("mt-3", className)} data-testid={testId}>
      <div className="mb-1.5 flex min-w-0 items-center justify-between gap-2">
        <h4 className="truncate text-caption font-semibold text-muted-foreground">
          {title}
        </h4>
        {action}
      </div>
      {children}
    </section>
  );
}

/**
 * Placeholder for the detail sections while the full entity record loads.
 *
 * The panel opens on a preview: the name, type, and the four stat tiles come
 * from the graph payload the canvas already holds, so those paint at once
 * and everything below them -- overview, key facts, relationships -- is
 * still in flight. Every one of those sections is conditional on its data,
 * so without this the panel showed a correct header above a tall empty
 * column, explained only by a small spinner in the corner.
 */
export function EntityDetailBodySkeleton() {
  const { t: i18nT } = useI18n();
  return (
    // Purely visual: the header's LoadingIndicator is already the live region
    // for this wait, so announcing here too would say it twice.
    <div aria-hidden data-testid="entity-detail-body-skeleton">
      <Section title={i18nT("Overview")}>
        <div className="space-y-1.5">
          {["w-full", "w-[92%]", "w-[64%]"].map(
            (width, index) => (
              <Skeleton key={index} className={`h-2.5 ${width}`} />
            ),
          )}
        </div>
      </Section>
      <Section title={i18nT("Key Facts")}>
        <div className="space-y-2">
          {["w-16", "w-24", "w-20"].map(
            (labelWidth, index) => (
              <div
                key={index}
                className="rounded border border-border bg-background p-2"
              >
                <Skeleton className={`mb-1.5 h-2 ${labelWidth}`} />
                <Skeleton
                  className={index === 1 ? "h-2.5 w-3/4" : "h-2.5 w-1/2"}
                />
              </div>
            ),
          )}
        </div>
      </Section>
      <Section title={i18nT("Links")}>
        <div className="space-y-1.5">
          {["w-2/3", "w-1/2", "w-3/4", "w-2/5"].map(
            (nameWidth, index) => (
              <div
                key={index}
                className="rounded border border-border bg-background p-2"
              >
                <div className="flex items-center gap-1.5">
                  <Skeleton className="size-3 shrink-0 rounded-[2px]" />
                  <Skeleton className={`h-2.5 ${nameWidth}`} />
                </div>
                <Skeleton className="mt-1.5 h-2 w-1/3" />
              </div>
            ),
          )}
        </div>
      </Section>
    </div>
  );
}

export function MiniStat({
  label,
  value,
  tone = "default",
}: {
  label: string;
  value: string;
  tone?: "default" | "warn";
}) {
  return (
    <div className="rounded border border-border bg-background px-2 py-1">
      <div className="text-caption text-muted-foreground">{label}</div>
      <div
        className={cn(
          "mt-0.5 truncate font-medium capitalize",
          tone === "warn"
            ? "text-amber-700 dark:text-amber-300"
            : "text-foreground",
        )}
      >
        {value}
      </div>
    </div>
  );
}
