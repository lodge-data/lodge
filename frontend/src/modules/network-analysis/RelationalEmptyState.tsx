import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n";
import {
  RELATIONAL_EMPTY_MESSAGES,
  relationalEmptyActions,
  relationalEmptyCause,
} from "./relationalEmptyCause";
import type { GraphMeta, NetworkFilters } from "./types";

export function RelationalEmptyState({
  meta,
  filters,
  error,
  onReload,
}: {
  meta: GraphMeta | null;
  filters: NetworkFilters;
  error: string | null;
  onReload: (overrides: Partial<NetworkFilters>) => void;
}) {
  const { t: i18nT } = useI18n();
  const cause = relationalEmptyCause(meta, filters, error);
  const actions = relationalEmptyActions(cause, filters);
  return (
    <div
      className="flex h-full flex-col items-center justify-center gap-2 px-4 text-center text-xs text-muted-foreground"
      data-testid="relational-empty-state"
      data-cause={cause}
    >
      <span>{i18nT(RELATIONAL_EMPTY_MESSAGES[cause])}</span>
      {cause === "error" ? (
        <span className="max-w-md break-words text-destructive">{error}</span>
      ) : null}
      {actions.length > 0 ? (
        <div className="flex gap-2">
          {actions.map((action, index) => (
            <Button
              key={index}
              type="button"
              size="sm"
              variant="outline"
              onClick={() => onReload(action.overrides)}
            >
              {i18nT(action.label)}
            </Button>
          ))}
        </div>
      ) : null}
    </div>
  );
}
