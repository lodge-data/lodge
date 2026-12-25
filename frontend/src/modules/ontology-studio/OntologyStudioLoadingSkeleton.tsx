import { useDensity } from "@/components/ui/density-context";
import { Skeleton } from "@/components/ui/skeleton";
import { SkeletonRows } from "@/components/ui/skeleton-patterns";
import { useI18n } from "@/lib/i18n";
import { initialOntologyStudioDeepLink } from "@/modules/research-agent/workspaces/ontologyStudioDeepLink";
import { modeForSection, type StudioSection } from "./api";
import { OntologyStudioNav } from "./OntologyStudioNav";

export function StudioContentSkeleton({
  section = "runtime",
  operations = false,
}: {
  section?: StudioSection;
  operations?: boolean;
}) {
  const { t } = useI18n();
  const compact = useDensity() === "compact";
  return (
    <div
      className="@container/studio flex h-full min-h-0 min-w-0 flex-1 flex-col overflow-hidden"
      aria-busy="true"
    >
      <div
        className="flex h-10 shrink-0 items-center gap-1 px-2"
        aria-hidden="true"
      >
        <Skeleton className={section === "runtime" && !operations ? "h-6 w-16" : "h-6 w-28"} />
        <Skeleton className="ml-auto h-7 w-2/5 max-w-96 rounded-full" />
        <Skeleton className="size-6 shrink-0" />
        <Skeleton className="size-6 shrink-0" />
      </div>
      {operations && (
        <Skeleton className="h-56 w-full shrink-0 rounded-none border-b" />
      )}
      <div className="flex min-h-0 flex-1 overflow-hidden">
        {section === "runtime" && !operations && (
          <div
            className="hidden w-56 shrink-0 space-y-2 px-3 py-2 @[700px]/studio:block"
            aria-hidden="true"
          >
            {[0, 1, 2, 3].map((row) => (
              <Skeleton key={row} className="h-9 w-full rounded-full" />
            ))}
          </div>
        )}
        <div
          className={`min-h-0 min-w-0 flex-1 overflow-hidden ${section === "runtime" && !operations ? "pl-3" : ""}`}
        >
          <div
            className={`${operations ? "h-10" : "h-11"} border-b`}
            aria-hidden="true"
          />
          <SkeletonRows
            label={t("Loading workspace...")}
            density={operations ? "compact" : undefined}
          />
        </div>
      </div>
      {!operations && (
        <div
          className={`${compact ? "h-8" : "h-10"} shrink-0 border-t`}
          aria-hidden="true"
        />
      )}
    </div>
  );
}

/** The same shell is used while the code chunk and workspace admission load. */
export function OntologyStudioLoadingSkeleton({
  workspaceId = "",
}: {
  workspaceId?: string;
}) {
  const { t } = useI18n();
  const { section, payload } = initialOntologyStudioDeepLink(
    window.location,
    workspaceId,
  );
  return (
    <div className="flex h-full w-full min-h-0 min-w-0 flex-col overflow-hidden bg-background">
      <span role="status" className="sr-only">
        {t("Loading workspace...")}
      </span>
      <div inert aria-hidden="true" className="flex min-h-0 flex-1 flex-col">
        <OntologyStudioNav
          mode={modeForSection(section)}
          section={section}
          workspaceId={workspaceId}
          activeWork={[]}
          pendingApprovalCount={0}
          curationCounts={null}
          validationErrors={0}
          onMode={() => {}}
          onNavigate={() => {}}
        >
          <StudioContentSkeleton
            section={section}
            operations={section === "runtime" && payload?.tab !== "records"}
          />
        </OntologyStudioNav>
      </div>
    </div>
  );
}
