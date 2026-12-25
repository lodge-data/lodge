import type { OperationRunSummary } from "@/modules/approvals/api";
import { runDecision } from "@/modules/approvals/operationReview";
import { EntityTypeIcon } from "@/modules/admin/entityTypes/EntityTypeIcon";
import { AssetAvatar } from "@/modules/workspace/AssetAvatar";
import { StatusPill } from "./OperationsRuntimeFields";
import { formatWhen, humanize } from "./operationsRuntimeFormat";
import { statusTone } from "./operationsRuntimeStatus";
import { LayerMark } from "./operationsRuntimeVisuals";
import type { RuntimeRelatedEntity } from "./types";
import { useI18n } from "@/lib/i18n";

export function RelatedEntitiesList({
  entities,
  truncated,
}: {
  entities: RuntimeRelatedEntity[];
  truncated: boolean;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  if (!entities.length) {
    return (
      <p className="px-4 py-3 text-xs text-muted-foreground">
        {truncated
          ? i18nT(
              "The list of related items is limited, but no readable related item was returned.",
            )
          : i18nT(
              "No links connect this item to another item.",
            )}
      </p>
    );
  }
  return (
    <div className="min-w-0 overflow-x-auto">
      {truncated ? (
        <div className="border-b border-amber-500/30 bg-amber-500/10 px-4 py-1.5 text-caption text-amber-700 dark:text-amber-300">
          {i18nRich(
            "Related items shown: {value0}. This panel limits links per item.",
            { value0: entities.length },
          )}
        </div>
      ) : null}
      <table className="w-full table-fixed text-left text-xs">
        <thead className="border-b border-border/70 text-caption uppercase tracking-wide text-muted-foreground">
          <tr>
            <th className="w-[24%] px-4 py-1.5 font-medium">
              {i18nT("Link")}
            </th>
            <th className="w-[32%] px-3 py-1.5 font-medium">
              {i18nT("Item")}
            </th>
            <th className="w-[22%] px-3 py-1.5 font-medium">{i18nT("Kind")}</th>
            <th className="w-[22%] px-3 py-1.5 font-medium">
              {i18nT("Layer")}
            </th>
          </tr>
        </thead>
        <tbody className="divide-y divide-border/70">
          {entities.map((entity) => (
            <tr
              key={entity.relationship_id}
              className="align-top hover:bg-surface-hover"
            >
              <td className="px-4 py-2 text-muted-foreground">
                <div className="truncate font-medium text-foreground">
                  {humanize(entity.relationship_type)}
                </div>
                <div className="truncate text-caption">
                  {relationshipDirection(entity)}
                </div>
              </td>
              <td className="px-3 py-2">
                <div className="flex min-w-0 items-center gap-2">
                  {/* Batched onto the row, so a table of entities without
                      pictures costs no requests at all. */}
                  {entity.avatar_url ? (
                    <AssetAvatar
                      avatarUrl={entity.avatar_url}
                      size={20}
                      alt={entity.canonical_name ?? ""}
                    />
                  ) : null}
                  <div className="truncate font-medium text-foreground">
                    {entity.canonical_name ?? i18nT("Restricted item")}
                  </div>
                </div>
              </td>
              <td className="px-3 py-2 text-muted-foreground">
                <div className="flex min-w-0 items-center gap-1.5">
                  <EntityTypeIcon
                    icon={entity.entity_type_icon}
                    className="h-3.5 w-3.5"
                  />
                  <span className="truncate">
                    {entity.entity_type_display_name}
                  </span>
                </div>
                <div className="truncate text-caption">{entity.entity_type}</div>
              </td>
              <td className="overflow-hidden px-3 py-2 text-muted-foreground">
                <LayerMark stratum={entity.entity_stratum} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function OperationRunList({
  runs,
  loading,
}: {
  runs: OperationRunSummary[];
  loading: boolean;
}) {
  const { t: i18nT } = useI18n();
  if (loading)
    return (
      <p className="px-4 py-3 text-xs text-muted-foreground">
        {i18nT("Loading runs.")}
      </p>
    );
  if (!runs.length)
    return (
      <p className="px-4 py-3 text-xs text-muted-foreground">
        {i18nT("No operation runs yet.")}
      </p>
    );
  return (
    <div className="min-w-0 overflow-x-auto">
      <table className="w-full table-fixed text-left text-xs">
        <thead className="border-b border-border/70 text-caption uppercase tracking-wide text-muted-foreground">
          <tr>
            <th className="w-[28%] px-4 py-1.5 font-medium">
              {i18nT("Operation")}
            </th>
            <th className="w-[14%] px-3 py-1.5 font-medium">
              {i18nT("Status")}
            </th>
            <th className="w-[18%] px-3 py-1.5 font-medium">
              {i18nT("Proposed")}
            </th>
            <th className="w-[16%] px-3 py-1.5 font-medium">
              {i18nT("Reviewer")}
            </th>
            <th className="px-3 py-1.5 font-medium">{i18nT("Result")}</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-border/70">
          {runs.map((run) => (
            <tr key={run.id} className="align-top hover:bg-surface-hover">
              <td className="px-4 py-2">
                <div className="truncate font-medium text-foreground">
                  {run.operation_display_name ??
                    run.operation_name ??
                    i18nT("Operation")}
                </div>
              </td>
              <td className="px-3 py-2 text-muted-foreground">
                <StatusPill
                  label={humanize(run.status)}
                  tone={statusTone(run.status)}
                />
              </td>
              <td className="px-3 py-2 text-muted-foreground">
                <div className="truncate">
                  {run.proposed_by_display_name ?? run.proposed_by_kind}
                </div>
                <div className="truncate text-caption">
                  {formatWhen(run.created_at)}
                </div>
              </td>
              <td className="px-3 py-2 text-muted-foreground">
                <RunReviewer run={run} />
              </td>
              <td className="px-3 py-2">
                {run.error ? (
                  <span className="line-clamp-2 text-destructive">
                    {run.error}
                  </span>
                ) : (
                  <span className="text-muted-foreground">
                    {i18nT("No error")}
                  </span>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function RunReviewer({ run }: { run: OperationRunSummary }) {
  const decision = runDecision(run);
  if (!decision) return <span>—</span>;
  return (
    <>
      <div className="truncate">{decision.name}</div>
      {decision.at ? (
        <div className="truncate text-caption">{formatWhen(decision.at)}</div>
      ) : null}
    </>
  );
}

function relationshipDirection(entity: RuntimeRelatedEntity): string {
  return entity.direction === "incoming" ? "Linked by" : "Links to";
}
