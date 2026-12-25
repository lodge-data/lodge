import type {
  ProjectionRunDetailItem,
  ProjectionRunStage,
} from "@/modules/admin/ontologyProjectionRuns/types";
import { formatNumber } from "@/lib/format";
import { defineSourceText, useI18n } from "@/lib/i18n";
import { FieldRow, InspectorSection } from "./ui";

function count(value: unknown): number | null {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0
    ? value
    : null;
}

/** Render the persisted worker counters, including zero, without inventing a percentage. */
export function ProjectionStageProgress({
  stage,
}: {
  stage: ProjectionRunStage;
}) {
  const { t } = useI18n();
  const done = count(stage.details.chunks_processed);
  const total = count(stage.details.total_chunks);
  const seen = count(stage.details.entities_seen);
  if (done === null && seen === null) return null;
  return (
    <span className="block text-muted-foreground" role="status">
      {done !== null
        ? total !== null
          ? t("{done} / {total} chunks processed", {
              done: formatNumber(done),
              total: formatNumber(total),
            })
          : t("{done} chunks processed", { done: formatNumber(done) })
        : null}
      {seen !== null
        ? t(" · {count} records found", { count: formatNumber(seen) })
        : null}
    </span>
  );
}

/** Extraction counts and canonical writes are different outcomes. */
export function ProjectionExtractionSummary({
  item,
}: {
  item: Pick<ProjectionRunDetailItem, "metadata_json" | "status">;
}) {
  const { t } = useI18n();
  const raw = item.metadata_json.funnel;
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const funnel = raw as Record<string, unknown>;
  const extracted = count(funnel.records_extracted);
  const bound = count(funnel.entities_bound);
  const unbound = count(funnel.entities_unbound);
  if (extracted === null && bound === null && unbound === null) return null;
  return (
    <InspectorSection label={defineSourceText("Extraction results")}>
      {extracted !== null ? (
        <FieldRow label={defineSourceText("Records extracted")}>
          {formatNumber(extracted)}
        </FieldRow>
      ) : null}
      {bound !== null ? (
        <FieldRow label={defineSourceText("Matched to types")}>
          {formatNumber(bound)}
        </FieldRow>
      ) : null}
      {unbound !== null ? (
        <FieldRow label={defineSourceText("Unbound at extraction")}>
          {formatNumber(unbound)}
        </FieldRow>
      ) : null}
      {unbound !== null && unbound > 0 ? (
        <p className="mt-2 text-xs text-amber-800 dark:text-amber-200">
          {t(
            "These records were saved for type review and were not added as entities. Bind or promote their types in Curation > Unbound, complete the source contract, then run extraction again when ready.",
          )}
        </p>
      ) : null}
    </InspectorSection>
  );
}
