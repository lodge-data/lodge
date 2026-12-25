import { useEffect, useState } from "react";
import { IconExternalLink, IconX } from "@tabler/icons-react";
import { apiFetch } from "@/api/client";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { DialogClose, DialogTitle } from "@/components/ui/dialog";
import { CompactIconButton } from "@/components/ui/compact-icon-button";
import { formatDateTime, formatNumber, formatRelativeAge } from "@/lib/format";
import { defineSourceText, useI18n, type LocalizedText } from "@/lib/i18n";
import {
  projectorLabel,
  resolutionModeLabel,
  statusLabel,
} from "@/modules/admin/ontologyCompleteness/helpers";
import type { CompletenessAsset } from "@/modules/admin/ontologyCompleteness/types";
import type { AssetKind } from "@/modules/workspace/api";
import { humanize } from "@/modules/admin/ontologyProjectionRuns/formatters";
import type {
  ProjectionRunFunnelMetadata,
  ProjectionRunListItem,
  ProjectionRunsResponse,
} from "@/modules/admin/ontologyProjectionRuns/types";
import {
  AssetAnnotationEditor,
  type AssetAnnotationPatch,
} from "@/modules/workspace/AssetAnnotations";
import { AssetMappingList } from "./AssetMappingList";
import { FieldRow, InspectorSection, StatusChip, type StatusTone } from "./ui";
import { coverageTone, lifecycleTone } from "./uiHelpers";
interface DocumentEntityFilter {
  id: string;
  name: string;
}

function runTone(status: string): StatusTone {
  if (status === "completed_with_errors") return "warning";
  return lifecycleTone(status);
}

function FunnelChip({ label, value }: { label: LocalizedText; value: number }) {
  const { t: i18nT } = useI18n();
  return (
    <span className="inline-flex items-baseline gap-1 rounded border border-border bg-muted/30 px-1.5 py-0.5 text-[11px]">
      <span className="font-semibold tabular-nums">{formatNumber(value)}</span>
      <span className="text-muted-foreground">{i18nT(label)}</span>
    </span>
  );
}

function FunnelDrop({ label, value }: { label: LocalizedText; value: number }) {
  const { t: i18nT } = useI18n();
  if (value <= 0) return <span className="text-muted-foreground">→</span>;
  return (
    <span className="inline-flex items-baseline gap-1 rounded border border-amber-500/40 bg-amber-500/10 px-1.5 py-0.5 text-[11px] font-medium text-amber-700 dark:text-amber-400">
      -{formatNumber(value)} {i18nT(label)}
    </span>
  );
}

function FunnelLine({ funnel }: { funnel: ProjectionRunFunnelMetadata }) {
  const extracted = funnel.records_extracted ?? 0;
  const parsed = funnel.records_parsed ?? 0;
  const bound = funnel.entities_bound ?? 0;
  const unbound = funnel.entities_unbound ?? 0;
  const relExtracted =
    funnel.relations_extracted ?? funnel.relations_parsed ?? 0;
  const relParsed = funnel.relations_parsed ?? 0;
  const relUnbound = funnel.relations_dropped_unbound ?? 0;
  const relUnresolved = funnel.relations_dropped_unresolved ?? 0;
  const edges = funnel.edges_created ?? 0;
  return (
    <div className="space-y-1.5">
      <div className="flex flex-wrap items-center gap-1">
        <FunnelChip label={defineSourceText("extracted")} value={extracted} />
        <FunnelDrop
          label={defineSourceText("parse fails")}
          value={extracted - parsed}
        />
        <FunnelChip label={defineSourceText("parsed")} value={parsed} />
        <FunnelDrop label={defineSourceText("unbound")} value={unbound} />
        <FunnelChip label={defineSourceText("bound")} value={bound} />
      </div>
      <div className="flex flex-wrap items-center gap-1">
        <FunnelChip
          label={defineSourceText("relations")}
          value={relExtracted}
        />
        <FunnelDrop
          label={defineSourceText("parse fails")}
          value={relExtracted - relParsed}
        />
        <FunnelChip label={defineSourceText("parsed")} value={relParsed} />
        <FunnelDrop
          label={defineSourceText("unbound ends")}
          value={relUnbound}
        />
        <FunnelDrop
          label={defineSourceText("unresolved")}
          value={relUnresolved}
        />
        <FunnelChip label={defineSourceText("edges")} value={edges} />
      </div>
    </div>
  );
}

export function AssetInspector({
  asset,
  projectId,
  onAnnotationsChanged,
  onViewEntities,
  onViewRuns,
  onConfigureContract,
  onManageMappings,
}: {
  asset: CompletenessAsset;
  projectId: string;
  onAnnotationsChanged: (patch: AssetAnnotationPatch) => void;
  onViewEntities: (filter: DocumentEntityFilter) => void;
  onViewRuns: (asset: CompletenessAsset) => void;
  onConfigureContract: (asset: CompletenessAsset) => void;
  onManageMappings: (asset: CompletenessAsset, startNew: boolean) => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  // The snapshot carries its asset id so a previous asset's run never renders
  // while the selected asset's fetch is in flight (avoids a synchronous reset).
  const [snapshot, setSnapshot] = useState<{
    assetId: string;
    run: ProjectionRunListItem | null;
    error?: string;
  } | null>(null);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const params = new URLSearchParams({
          project_id: projectId,
          source_asset_id: asset.asset_id,
          limit: "1",
        });
        const response = await apiFetch<ProjectionRunsResponse>(
          `/admin/ontology/projection-runs?${params}`,
        );
        if (!cancelled) {
          setSnapshot({
            assetId: asset.asset_id,
            run: response.items[0] ?? null,
          });
        }
      } catch (cause) {
        if (!cancelled)
          setSnapshot({
            assetId: asset.asset_id,
            run: null,
            error:
              cause instanceof Error
                ? cause.message
                : "Failed to load the latest run",
          });
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [projectId, asset.asset_id, asset.latest_materialized_at]);

  const latestRun = snapshot?.assetId === asset.asset_id ? snapshot.run : null;

  const resolutionEntries = Object.entries(asset.resolution_modes);

  return (
    <>
      <div className="shrink-0 border-b px-4 py-3 pr-12">
        <div className="absolute right-2 top-2">
          <DialogClose asChild>
            <CompactIconButton label={i18nT("Close")}>
              <IconX className="h-3.5 w-3.5" aria-hidden />
            </CompactIconButton>
          </DialogClose>
        </div>
        <DialogTitle className="break-words text-sm">{asset.name}</DialogTitle>
        <p className="text-xs text-muted-foreground">
          {statusLabel(asset.asset_kind)}
        </p>
      </div>
      <div className="min-h-0 overflow-y-auto px-4 py-3">
        <InspectorSection label={defineSourceText("Tags and note")}>
          <AssetAnnotationEditor
            projectId={projectId}
            kind={asset.asset_kind as AssetKind}
            assetId={asset.asset_id}
            tags={asset.tags}
            onChanged={onAnnotationsChanged}
          />
        </InspectorSection>

        {asset.asset_kind === "datatable" ? (
          <InspectorSection label={defineSourceText("Table mappings")}>
            <AssetMappingList
              asset={asset}
              onEdit={() => onManageMappings(asset, false)}
              onNew={() => onManageMappings(asset, true)}
            />
          </InspectorSection>
        ) : null}

        <InspectorSection label={defineSourceText("Coverage")}>
          <FieldRow label={defineSourceText("Status")}>
            <StatusChip tone={coverageTone(asset.status)}>
              {statusLabel(asset.status)}
            </StatusChip>
          </FieldRow>
          {/* A table's status is its worst mapping's, already explained above. */}
          {asset.reason &&
          !asset.mappings.some((mapping) => mapping.reason === asset.reason) ? (
            <FieldRow label={defineSourceText("Reason")}>
              {asset.reason}
            </FieldRow>
          ) : null}
          <FieldRow label={defineSourceText("Contract")}>
            {humanize(asset.contract_mode)} ·{" "}
            {statusLabel(asset.contract_status)}
          </FieldRow>
          {asset.contract_reason && asset.contract_reason !== asset.reason ? (
            <FieldRow label={defineSourceText("Contract note")}>
              {asset.contract_reason}
            </FieldRow>
          ) : null}
        </InspectorSection>

        <InspectorSection label={defineSourceText("Counts")}>
          <FieldRow label={defineSourceText("Entities")}>
            <span className="tabular-nums">
              {formatNumber(asset.entity_count)}
            </span>
          </FieldRow>
          <FieldRow label={defineSourceText("Relationships")}>
            <span className="tabular-nums">
              {formatNumber(asset.relationship_count)}
            </span>
          </FieldRow>
          <FieldRow label={defineSourceText("Projector")}>
            {projectorLabel(asset)}
          </FieldRow>
          {asset.failed_row_count > 0 ? (
            <FieldRow label={defineSourceText("Failed rows")}>
              <span className="tabular-nums text-red-600 dark:text-red-400">
                {formatNumber(asset.failed_row_count)}
              </span>
            </FieldRow>
          ) : null}
          <FieldRow label={defineSourceText("Last materialized")}>
            {asset.latest_materialized_at
              ? formatDateTime(asset.latest_materialized_at)
              : i18nT("Never")}
          </FieldRow>
        </InspectorSection>

        {resolutionEntries.length > 0 ? (
          <InspectorSection label={defineSourceText("Resolution")}>
            {resolutionEntries.map(([type, mode]) => (
              <FieldRow key={type} label={type}>
                {resolutionModeLabel(mode)}
              </FieldRow>
            ))}
          </InspectorSection>
        ) : null}

        {asset.entity_types.length > 0 ? (
          <InspectorSection label={defineSourceText("Entity types")}>
            <div className="flex flex-wrap gap-1">
              {asset.entity_types.map((type) => (
                <Badge
                  key={type}
                  variant="outline"
                  className="max-w-full whitespace-normal [overflow-wrap:anywhere]"
                >
                  {type}
                </Badge>
              ))}
            </div>
          </InspectorSection>
        ) : null}

        <InspectorSection label={defineSourceText("Latest run")}>
          {latestRun ? (
            <div className="space-y-2">
              <div className="flex items-center gap-2">
                <StatusChip tone={runTone(latestRun.status)}>
                  {statusLabel(latestRun.status)}
                </StatusChip>
                <span className="text-xs text-muted-foreground">
                  {formatRelativeAge(latestRun.started_at)}
                  {latestRun.duration_seconds != null
                    ? i18nT("· {value0}s", {
                        value0: Math.round(latestRun.duration_seconds),
                      })
                    : ""}
                </span>
              </div>
              {latestRun.funnel.records_extracted != null ? (
                <FunnelLine funnel={latestRun.funnel} />
              ) : null}
            </div>
          ) : (
            <p className="text-xs text-muted-foreground" role="status">
              {snapshot?.assetId !== asset.asset_id
                ? i18nT("Loading latest run...")
                : snapshot.error ||
                  i18nT("No projection runs for this asset yet.")}
            </p>
          )}
        </InspectorSection>

        <InspectorSection label={defineSourceText("Actions")}>
          <div className="flex flex-wrap gap-1.5">
            {asset.asset_kind === "document" ? (
              <Button
                size="xs"
                variant="outline"
                onClick={() =>
                  onViewEntities({ id: asset.asset_id, name: asset.name })
                }
              >
                <IconExternalLink className="h-3.5 w-3.5" />
                {i18nRich("View entities")}
              </Button>
            ) : null}
            <Button
              size="xs"
              variant="outline"
              onClick={() => onViewRuns(asset)}
            >
              <IconExternalLink className="h-3.5 w-3.5" />
              {i18nT("View runs")}
            </Button>
            <Button
              size="xs"
              variant="ghost"
              onClick={() => onConfigureContract(asset)}
            >
              {i18nT("Configure contract")}
            </Button>
          </div>
        </InspectorSection>
      </div>
    </>
  );
}
