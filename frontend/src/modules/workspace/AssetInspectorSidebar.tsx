import {
  IconArchive,
  IconArchiveOff,
  IconCopy,
  IconExternalLink,
  IconInfoCircle,
  IconPencil,
  IconPin,
  IconPinnedOff,
  IconSourceCode,
  IconTrash,
  IconX,
} from "@tabler/icons-react";
import { useState } from "react";
import { toast } from "sonner";

import { useDelayedLoading } from "@/hooks/useDelayedLoading";
import { Button } from "@/components/ui/button";
import { CompactIconButton } from "@/components/ui/compact-icon-button";
import { AssetInfoSection } from "@/modules/asset-info/AssetInfoLayout";
import { cn } from "@/lib/utils";
import type { AssetDescriptor } from "./api";
import {
  assetSummary,
  metricLabel,
  sourceLineageCopy,
  useAssetSourceLineage,
  useMiniAssetDetail,
} from "./assetInspectorDetail";
import { AssetAvatarControl } from "./AssetAvatarControl";
import { entityTypeMarkIcon } from "@/modules/admin/entityTypes/entityTypeMarkIcon";
import { AssetAvatar } from "./AssetAvatar";
import { getAssetKindMeta } from "./assetKindMeta";
import { formatRelative, formatSize } from "./format";
import { TagChip } from "./TagChip";
import { useUpstreamPendingTooltip } from "./useUpstreamPendingTooltip";
import { LightweightTooltip } from "@/components/ui/lightweight-tooltip";
import {
  preloadAssetInfoRoute,
  preloadResearchRoute,
} from "./assetInfoPreload";
import { defineSourceText, defineText, useI18n } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

interface AssetInspectorSidebarProps {
  projectId: string | undefined;
  asset: AssetDescriptor | null;
  pinned: boolean;
  onClose: () => void;
  onOpen: (asset: AssetDescriptor) => void;
  onInfo: (asset: AssetDescriptor) => void;
  onRename?: (asset: AssetDescriptor) => void;
  onDelete?: (asset: AssetDescriptor) => void;
  onArchive?: (asset: AssetDescriptor) => Promise<void> | void;
  onRestore?: (asset: AssetDescriptor) => Promise<void> | void;
  onPin?: (asset: AssetDescriptor) => Promise<void> | void;
  onUnpin?: (asset: AssetDescriptor) => Promise<void> | void;
}

export function AssetInspectorSidebar({
  asset,
  ...props
}: AssetInspectorSidebarProps) {
  if (!asset) return null;
  // Keyed: the panel holds per-asset state (a picture set moments ago, how
  // long this summary has been waiting), and selecting another asset must
  // start that state over rather than inherit it.
  return <AssetInspectorSidebarContent key={asset.id} asset={asset} {...props} />;
}

function AssetInspectorSidebarContent({
  projectId,
  asset,
  pinned,
  onClose,
  onOpen,
  onInfo,
  onRename,
  onDelete,
  onArchive,
  onRestore,
  onPin,
  onUnpin,
}: Omit<AssetInspectorSidebarProps, "asset"> & { asset: AssetDescriptor }) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const meta = getAssetKindMeta(asset.kind);
  const Icon =
    asset.kind === "entity"
      ? entityTypeMarkIcon(asset.entity_type_icon, asset.entity_type_color)
      : meta.Icon;
  // Held locally so setting a picture updates the panel immediately; the list
  // picks it up on its next refresh.
  const [avatarOverride, setAvatarOverride] = useState<
    string | null | undefined
  >(undefined);
  const avatarUrl =
    avatarOverride === undefined ? asset.avatar_url : avatarOverride;
  const isArchived = asset.archived_at !== null;
  const sizeText =
    asset.size_metric !== null && asset.size_metric !== undefined
      ? formatSize(
          asset.kind,
          asset.size_metric,
          asset.thumbnail?.processing_status,
        )
      : null;
  const quality = qualityCopy(asset.quality_status);
  const staleness = stalenessCopy(asset.staleness);
  const upstreamPendingTooltip = useUpstreamPendingTooltip(asset);
  const mini = useMiniAssetDetail(asset);
  const sourceLineage = useAssetSourceLineage(asset);
  const immediateSummary = assetSummary(
    asset,
    i18nT(meta.displayName),
    sizeText,
  );
  const showSummaryLoading = mini.summaryLoading && !mini.summary;
  // An entity's summary is written by a model the first time anyone opens it,
  // so a wait that runs past a couple of seconds is generation rather than a
  // slow read. Saying so beats three grey bars that explain nothing.
  const summaryIsGenerating = useDelayedLoading(
    showSummaryLoading && asset.kind === "entity",
    2_500,
  );
  const displaySummary =
    mini.summary ?? (mini.requiresDetail ? null : immediateSummary);
  const canEdit = Boolean(onRename || onDelete || onArchive || onRestore);

  const copyLink = () => {
    navigator.clipboard.writeText(
      `${window.location.origin}${meta.detailPath(asset.project_id ?? projectId ?? "", asset.id)}`,
    );
    toast.success(i18nT("Link copied"));
  };
  const handleOpenIntent = () => preloadAssetInfoRoute(asset);
  const handleChatIntent = () => preloadResearchRoute();

  return (
    <aside
      className="bg-background flex h-full w-[22rem] shrink-0 flex-col border-l border-border xl:w-[24rem]"
      aria-label={i18nT("Asset details")}
      data-testid="workspace-asset-inspector"
    >
      <header className="flex min-h-10 items-center gap-1.5 border-b border-border px-2 py-1">
        <CompactIconButton label={defineSourceText("Close asset details")} onClick={onClose}>
          <IconX className="h-4 w-4" />
        </CompactIconButton>
        <div className="flex min-w-0 flex-1 items-center gap-1.5">
          <Icon className={cn("h-4 w-4 shrink-0", meta.accentTextClass)} />
          <span className="text-xs font-semibold">
            {i18nT(meta.displayName)}
          </span>
        </div>
        <CompactIconButton label={defineSourceText("Copy asset link")} onClick={copyLink}>
          <IconCopy className="h-4 w-4" />
        </CompactIconButton>
        {onPin && onUnpin ? (
          <CompactIconButton
            label={pinned ? defineSourceText("Unpin asset") : defineSourceText("Pin asset")}
            onClick={() => void (pinned ? onUnpin(asset) : onPin(asset))}
          >
            {pinned ? (
              <IconPinnedOff className="h-4 w-4" />
            ) : (
              <IconPin className="h-4 w-4" />
            )}
          </CompactIconButton>
        ) : null}
      </header>

      <div className="min-h-0 flex-1 overflow-auto px-4 py-4">
        <section className="mb-5 min-w-0">
          {/* The picture is the control: clicking or dropping onto it sets
              the asset's own image, so what you change and what you see are
              the same object. */}
          {canEdit ? (
            <AssetAvatarControl
              className="mb-3"
              assetKind={asset.kind}
              assetId={asset.id}
              avatarUrl={avatarUrl}
              Icon={Icon}
              name={asset.name}
              size={48}
              onChange={setAvatarOverride}
            />
          ) : (
            <AssetAvatar
              avatarUrl={avatarUrl}
              Icon={Icon}
              size={48}
              alt={asset.name}
              className="mb-3"
            />
          )}
          <h2 className="text-base font-semibold leading-snug">{asset.name}</h2>
          <div className="mt-2 flex flex-wrap gap-1">
            {quality ? (
              <StatusPill tone={quality.tone} label={i18nT(quality.label)} />
            ) : null}
            {staleness ? (
              <StatusPill
                tone={staleness.tone}
                label={i18nT(staleness.label)}
                tooltip={
                  asset.staleness === "upstream_pending"
                    ? upstreamPendingTooltip
                    : undefined
                }
              />
            ) : null}
            {isArchived ? <StatusPill tone="neutral" label={defineSourceText("Archived")} /> : null}
          </div>
          <div className="mt-3 min-h-24">
            {showSummaryLoading ? (
              <SummaryLoading generating={summaryIsGenerating} />
            ) : mini.summaryError ? (
              <p className="text-sm leading-6 text-muted-foreground">
                {mini.summaryError}
              </p>
            ) : displaySummary ? (
              <p className="text-sm leading-6 text-foreground/80">
                {displaySummary}
              </p>
            ) : (
              <p className="text-sm leading-6 text-muted-foreground">
                {i18nT("No summary has been recorded yet.")}
              </p>
            )}
          </div>
        </section>

        <div className="mb-5 flex items-center gap-1">
          <Button
            size="sm"
            className="h-8 flex-1 gap-1.5"
            onClick={() => onOpen(asset)}
            onFocus={meta.chatKind ? handleChatIntent : handleOpenIntent}
            onPointerEnter={meta.chatKind ? handleChatIntent : handleOpenIntent}
            data-testid="workspace-inspector-open"
          >
            <IconExternalLink className="h-3.5 w-3.5" />
            {i18nT("Open")}
          </Button>
          {meta.chatKind ? (
            <CompactIconButton
              label={defineSourceText("Asset info")}
              size="icon-sm"
              variant="outline"
              onClick={() => onInfo(asset)}
              onFocus={handleOpenIntent}
              onPointerEnter={handleOpenIntent}
              data-testid="workspace-inspector-info"
            >
              <IconInfoCircle className="h-4 w-4" />
            </CompactIconButton>
          ) : null}
          {onRename ? (
            <CompactIconButton
              label={defineSourceText("Rename asset")}
              size="icon-sm"
              variant="outline"
              onClick={() => onRename(asset)}
            >
              <IconPencil className="h-4 w-4" />
            </CompactIconButton>
          ) : null}
          {isArchived && onRestore ? (
            <CompactIconButton
              label={defineSourceText("Restore asset")}
              size="icon-sm"
              variant="outline"
              onClick={() => void onRestore(asset)}
            >
              <IconArchiveOff className="h-4 w-4" />
            </CompactIconButton>
          ) : !isArchived && onArchive ? (
            <CompactIconButton
              label={defineSourceText("Archive asset")}
              size="icon-sm"
              variant="outline"
              onClick={() => void onArchive(asset)}
            >
              <IconArchive className="h-4 w-4" />
            </CompactIconButton>
          ) : null}
          {onDelete ? (
            <CompactIconButton
              label={defineSourceText("Delete asset")}
              size="icon-sm"
              variant="outline"
              onClick={() => onDelete(asset)}
            >
              <IconTrash className="h-4 w-4" />
            </CompactIconButton>
          ) : null}
        </div>

        <AssetInfoSection
          title={i18nT("Snapshot")}
          contentClassName="max-h-none overflow-visible pr-0"
        >
          <dl className="grid gap-2 text-sm">
            <DetailRow
              label={defineSourceText("Updated")}
              value={formatRelative(asset.updated_at)}
            />
            {mini.primaryMetric ? (
              <DetailRow
                label={i18nT(mini.primaryMetric.label)}
                value={mini.primaryMetric.value}
              />
            ) : sizeText ? (
              <DetailRow label={metricLabel(asset.kind)} value={sizeText} />
            ) : null}
            {mini.secondaryMetric ? (
              <DetailRow
                label={i18nT(mini.secondaryMetric.label)}
                value={mini.secondaryMetric.value}
              />
            ) : null}
          </dl>
        </AssetInfoSection>

        <AssetInfoSection
          title={i18nT("Source")}
          icon={
            <IconSourceCode className="h-3.5 w-3.5 text-muted-foreground" />
          }
          contentClassName="max-h-none overflow-visible pr-0"
        >
          <div className="space-y-2 text-sm leading-6 text-foreground/80">
            <p>{i18nT(sourceLineageCopy(sourceLineage, mini.sourceSummary))}</p>
            {mini.provenanceSummary ? (
              <p className="text-muted-foreground">{mini.provenanceSummary}</p>
            ) : asset.last_materialized_at ? (
              <p className="text-muted-foreground">
                {i18nRich("Materialized {value0}.", {
                  value0: formatRelative(asset.last_materialized_at),
                })}
              </p>
            ) : null}
          </div>
        </AssetInfoSection>

        {asset.tags.length > 0 ? (
          <AssetInfoSection title={i18nT("Tags")} contentClassName="max-h-24">
            <div className="flex flex-wrap gap-1">
              {asset.tags.map((tag) => (
                <TagChip key={tag.label} tag={tag} compact />
              ))}
            </div>
          </AssetInfoSection>
        ) : null}
      </div>
    </aside>
  );
}

function DetailRow({ label, value }: { label: LocalizedText; value: string }) {
  const { t: i18nT } = useI18n();
  return (
    <div className="grid grid-cols-[5rem_minmax(0,1fr)] gap-3">
      <dt className="text-muted-foreground">{i18nT(label)}</dt>
      <dd className="min-w-0 text-foreground">{value}</dd>
    </div>
  );
}

export function SummaryLoading({ generating = false }: { generating?: boolean }) {
  const { t: i18nT } = useI18n();
  const label = generating
    ? i18nT("Writing the summary…")
    : i18nT("Loading the summary…");
  return (
    <div
      className="space-y-2 pt-1"
      role="status"
      aria-busy="true"
      aria-live="polite"
      data-testid="asset-summary-loading"
    >
      <p className="text-sm leading-6 text-muted-foreground">{label}</p>
      <div className="h-3 w-11/12 rounded-full bg-muted" />
      <div className="h-3 w-4/5 rounded-full bg-muted" />
    </div>
  );
}

type StatusTone = "green" | "amber" | "blue" | "red" | "neutral";

function StatusPill({
  tone,
  label,
  tooltip,
}: {
  tone: StatusTone;
  label: LocalizedText;
  tooltip?: string;
}) {
  const { t: i18nT } = useI18n();
  const pill = (
    <span
      className={cn(
        "inline-flex h-5 items-center rounded-full border px-1.5 text-caption font-medium",
        toneClasses(tone),
      )}
      aria-label={tooltip ? `${i18nT(label)}: ${tooltip}` : undefined}
    >
      {i18nT(label)}
    </span>
  );
  return tooltip ? (
    <LightweightTooltip
      label={tooltip}
      contentClassName="max-w-[280px] whitespace-normal"
    >
      {pill}
    </LightweightTooltip>
  ) : (
    pill
  );
}

function qualityCopy(status: AssetDescriptor["quality_status"]): {
  label: LocalizedText;
  tone: StatusTone;
} | null {
  switch (status) {
    case "pass":
      return { label: defineText("High trust"), tone: "green" };
    case "fail":
      return { label: defineText("Needs review"), tone: "amber" };
    case "error":
      return { label: defineText("Check failed"), tone: "red" };
    case "not_run":
    case "no_rules":
      return null;
  }
}

function stalenessCopy(status: AssetDescriptor["staleness"]): {
  label: LocalizedText;
  tone: StatusTone;
} | null {
  switch (status) {
    case "fresh":
      return { label: defineText("Fresh"), tone: "green" };
    case "stale":
      return { label: defineText("Stale"), tone: "amber" };
    case "upstream_pending":
      return { label: defineText("Upstream updating"), tone: "blue" };
    case "unknown":
    case null:
      return null;
  }
}

function toneClasses(tone: StatusTone): string {
  switch (tone) {
    case "green":
      return "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300";
    case "amber":
      return "border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-300";
    case "blue":
      return "border-sky-500/30 bg-sky-500/10 text-sky-700 dark:text-sky-300";
    case "red":
      return "border-red-500/30 bg-red-500/10 text-red-700 dark:text-red-300";
    case "neutral":
      return "border-border bg-muted/40 text-muted-foreground";
  }
}
