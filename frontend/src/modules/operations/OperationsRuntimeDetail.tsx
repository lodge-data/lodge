import { Button } from "@/components/ui/button";
import { OperationReviewCard } from "@/modules/approvals/OperationReviewCard";
import {
  isAwaitingReview,
  type OperationRunSummary,
} from "@/modules/approvals/api";
import { useI18n } from "@/lib/i18n";
import { ObjectLifecycleSection } from "./ObjectLifecycleSection";
import { InfoSection, PropertyList, StatusPill } from "./OperationsRuntimeFields";
import { OperationRunList, RelatedEntitiesList } from "./OperationsRuntimeTables";
import { formatWhen } from "./operationsRuntimeFormat";
import { statusTone } from "./operationsRuntimeStatus";
import type { RuntimeObject } from "./types";
import { Inspector } from "@/modules/ontology-studio/ui";

export function OperationsRuntimeDetail({
  object,
  runs,
  loadingRuns,
  refreshKey,
  onClose,
  onOpenModel,
  onDone,
}: {
  object: RuntimeObject | null;
  runs: OperationRunSummary[];
  loadingRuns: boolean;
  refreshKey: number;
  onClose: () => void;
  onOpenModel: (name: string) => void;
  onDone: () => void | Promise<void>;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  if (!object) return null;
  const pendingRuns = runs.filter((run) => isAwaitingReview(run.status));
  return (
    <Inspector
      title={
        <span className="flex min-w-0 flex-wrap items-center gap-2">
          <span className="min-w-0 [overflow-wrap:anywhere]">{object.canonical_name ?? i18nT("Restricted item")}</span>
          <StatusPill label={object.state_display_name} tone={statusTone(object.state)} />
        </span>
      }
      subtitle={
        <span className="flex flex-wrap gap-x-3">
          <span>{object.entity_type_display_name}</span>
          <span>{i18nRich("Updated {value0}", { value0: formatWhen(object.updated_at) })}</span>
          <span>{i18nRich("{value0} pending approval", { value0: object.pending_approval_count })}</span>
        </span>
      }
      actions={
        <Button size="sm" variant="outline" className="h-7 px-2 text-xs" onClick={() => onOpenModel(object.entity_type)}>
          {i18nT("See blueprint")}
        </Button>
      }
      onClose={onClose}
    >
      <div className="-mx-4 -my-3">
        <div className="px-3 pb-1">
          <ObjectLifecycleSection entityId={object.id} refreshKey={refreshKey} />
        </div>
        <InfoSection title={i18nT("Item details")}>
          <PropertyList properties={object.properties} />
        </InfoSection>
        <InfoSection title={i18nT("Related Items")}>
          <RelatedEntitiesList entities={object.related_entities} truncated={object.related_entities_truncated} />
        </InfoSection>
        <InfoSection title={i18nT("Operator Review")}>
          {loadingRuns ? (
            <p className="px-4 py-3 text-xs text-muted-foreground">{i18nT("Loading operation runs.")}</p>
          ) : pendingRuns.length ? (
            <div className="space-y-2 p-3">
              {pendingRuns.map((run) => <OperationReviewCard key={run.id} run={run} onDone={onDone} />)}
            </div>
          ) : (
            <p className="px-4 py-3 text-xs text-muted-foreground">{i18nT("No operation is waiting for approval on this object.")}</p>
          )}
        </InfoSection>
        <InfoSection title={i18nT("Operation Runs")}>
          <OperationRunList runs={runs} loading={loadingRuns} />
        </InfoSection>
      </div>
    </Inspector>
  );
}
