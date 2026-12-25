import { useI18n } from "@/lib/i18n";
import { Button } from "@/components/ui/button";
import { mappingStatusBannerKind } from "./mappingStatusModel";

/** Pending and failed reads never claim the table has no active mapping. */
export function MappingStatusBanner({
  mappingStatusUnknown,
  activeMappingCount,
  loading = false,
  error,
  onRetry,
}: {
  mappingStatusUnknown: boolean;
  activeMappingCount: number;
  loading?: boolean;
  error?: string | null;
  onRetry?: () => void;
}) {
  const { t: i18nT } = useI18n();
  if (loading)
    return (
      <div role="status" className="text-xs text-muted-foreground">
        {i18nT("Loading mappings…")}
      </div>
    );
  if (error)
    return (
      <div role="alert" className="text-xs text-destructive">
        {error}
        {onRetry && (
          <Button variant="ghost" size="xs" onClick={onRetry}>
            {i18nT("Retry")}
          </Button>
        )}
      </div>
    );
  const bannerKind = mappingStatusBannerKind(
    mappingStatusUnknown,
    activeMappingCount,
  );
  if (bannerKind === "unknown") {
    return (
      <div className="border border-dashed border-border bg-muted/20 px-3 py-2 text-xs text-muted-foreground">
        {i18nT("Ontology mapping status is not available for your role.")}
      </div>
    );
  }
  if (bannerKind === "none-active") {
    return (
      <div className="rounded border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-800 dark:text-amber-200">
        {i18nT(
          "No active mapping. This table will stay a DataTable and will not become ontology until a mapping is activated and materialized.",
        )}
      </div>
    );
  }
  return (
    <div className="rounded border border-emerald-500/30 bg-emerald-500/10 px-3 py-2 text-xs text-emerald-800 dark:text-emerald-200">
      {i18nT(
        "{count, plural, one {# active mapping can materialize this table into ontology entities through the projection policy runner.} other {# active mappings can materialize this table into ontology entities through the projection policy runner.}}",
        {
          count: activeMappingCount,
        },
      )}
    </div>
  );
}
