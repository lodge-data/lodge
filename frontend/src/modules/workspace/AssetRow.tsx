import { lazy, Suspense, useState } from "react";
import {
  ShellAlertTriangleIcon,
  ShellArchiveIcon,
  ShellDotsVerticalIcon,
} from "@/components/layout/ShellIcons";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { type AssetDescriptor } from "./api";
import { AssetListThumbnail } from "./AssetListThumbnail";
import { selectionCheckboxProps } from "./selectionOps";
import { getAssetKindMeta } from "./assetKindMeta";
import { formatRelative, formatSize } from "./format";
import { LiveAssetButton } from "./LiveAssetButton";
import { UpstreamPendingBadge } from "./UpstreamPendingBadge";
import { TagChip } from "./TagChip";
import { preloadAssetInfoRoute } from "./assetInfoPreload";
import { useI18n } from "@/lib/i18n";
import { getActiveLocale } from "@/lib/i18n";

const LazyTagEditor = lazy(() =>
  import("./TagEditor").then((module) => ({ default: module.TagEditor })),
);

const LazyAssetRowActions = lazy(() =>
  import("./AssetRowActions").then((module) => ({
    default: module.AssetRowActions,
  })),
);

interface AssetRowProps {
  asset: AssetDescriptor;
  onClick?: (asset: AssetDescriptor) => void;
  onRename?: (asset: AssetDescriptor) => void;
  onDelete?: (asset: AssetDescriptor) => void;
  onPublish?: (asset: AssetDescriptor) => void;
  /** Attach a new tag to this asset. Omitting hides the "+ Tag" chip;
   * existing chips still render. Shown only on hover so dense rows
   * stay uncluttered. */
  onAddTag?: (
    asset: AssetDescriptor,
    label: string,
    color?: string,
  ) => Promise<void> | void;
  /** Remove a tag by label. Omitting leaves chips non-dismissible. */
  onRemoveTag?: (asset: AssetDescriptor, label: string) => Promise<void> | void;
  /** Archive or restore this asset. The row infers which action to show
   * based on ``asset.archived_at``; omit to hide both menu items. */
  onArchive?: (asset: AssetDescriptor) => Promise<void> | void;
  onRestore?: (asset: AssetDescriptor) => Promise<void> | void;
  /** Pin / unpin this asset to the project's sticky pinned section.
   * The row infers which action to show based on ``pinned``; omit
   * either callback to hide both menu items. */
  onPin?: (asset: AssetDescriptor) => Promise<void> | void;
  onUnpin?: (asset: AssetDescriptor) => Promise<void> | void;
  onToggleLive?: (asset: AssetDescriptor) => Promise<void> | void;
  pinned?: boolean;
  /** When defined, the row renders a selection checkbox that always
   * shows; when undefined, no checkbox is rendered at all. */
  selected?: boolean;
  /** Toggle this row's selection. ``shiftKey`` is set when the user
   * held Shift, which the parent uses to expand a range from the last
   * anchor instead of just toggling one row. */
  onToggleSelect?: (asset: AssetDescriptor, shiftKey?: boolean) => void;
  /** True when any row in the list is currently selected. Used to
   * keep the checkbox visible even when the row isn't hovered. */
  anySelected?: boolean;
  /** Highlights the row as keyboard-focused (j/k navigation). */
  focused?: boolean;
  /** Highlights the row whose details are shown in the workspace sidebar. */
  active?: boolean;
}

/** Two-line asset row: thumbnail + name (primary) over kind + meta strip
 * (secondary), with tags and the action menu on the right. The visual
 * weight goes to the asset name; kind and timing are pushed to a
 * smaller secondary line so the eye can scan a long list by name first.
 *
 * A 2px left-edge accent in the kind's color makes the type
 * identifiable peripherally without dominating the row.
 */
export function AssetRow({
  asset,
  onClick,
  onRename,
  onDelete,
  onPublish,
  onAddTag,
  onRemoveTag,
  onArchive,
  onRestore,
  onPin,
  onUnpin,
  onToggleLive,
  pinned,
  selected,
  onToggleSelect,
  anySelected,
  focused,
  active,
}: AssetRowProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [tagEditorRequested, setTagEditorRequested] = useState(false);
  const [actionMenuRequested, setActionMenuRequested] = useState(false);
  const [actionMenuOpen, setActionMenuOpen] = useState(false);
  const meta = getAssetKindMeta(asset.kind);

  const handleClick = () => {
    onClick?.(asset);
  };
  const handleOpenIntent = () => preloadAssetInfoRoute(asset);

  const showCheckbox = onToggleSelect !== undefined;
  const isArchived = asset.archived_at !== null;
  const sizeText =
    asset.size_metric !== null && asset.size_metric !== undefined
      ? formatSize(
          asset.kind,
          asset.size_metric,
          asset.thumbnail?.processing_status,
        )
      : null;
  return (
    <div
      className={cn(
        "group relative flex w-full items-center gap-3 border-l-2 border-transparent px-4 py-2.5 transition-colors",
        "hover:bg-surface-hover hover:border-l-[color:currentColor]",
        meta.accentTextClass,
        selected && "bg-muted/30",
        active && "bg-surface-selected font-medium",
        focused && "bg-surface-hover ring-1 ring-inset ring-selection-border",
        isArchived && "opacity-60",
      )}
      data-testid={`workspace-asset-${asset.kind}`}
      data-asset-id={asset.id}
      data-selected={selected ? "true" : undefined}
      data-active={active ? "true" : undefined}
      data-archived={isArchived ? "true" : undefined}
      onPointerEnter={handleOpenIntent}
    >
      {showCheckbox && (
        <input
          type="checkbox"
          checked={!!selected}
          {...selectionCheckboxProps(asset, onToggleSelect)}
          aria-label={i18nT("Select {value0}", { value0: asset.name })}
          data-testid="asset-row-checkbox"
          className={cn(
            "text-primary border-border h-3.5 w-3.5 shrink-0 cursor-pointer rounded transition-opacity",
            selected || anySelected
              ? "opacity-100"
              : "opacity-0 group-hover:opacity-100",
          )}
        />
      )}
      <button
        type="button"
        onClick={handleClick}
        onFocus={handleOpenIntent}
        aria-label={i18nT("Open {value0}", { value0: asset.name })}
        className="focus-visible:outline-primary/70 shrink-0 focus-visible:outline focus-visible:outline-2"
      >
        <AssetListThumbnail asset={asset} />
      </button>

      <button
        type="button"
        onClick={handleClick}
        onFocus={handleOpenIntent}
        className="focus-visible:outline-primary/70 flex min-w-0 flex-1 flex-col items-start gap-0.5 text-left focus-visible:outline focus-visible:outline-2"
      >
        <div className="flex w-full min-w-0 items-center gap-2">
          <span className="text-foreground truncate text-[13.5px] font-semibold tracking-tight">
            {asset.name}
          </span>
          {isArchived && (
            <span
              className="bg-muted text-muted-foreground inline-flex shrink-0 items-center gap-1 rounded-full border px-1.5 py-px text-caption font-medium uppercase tracking-wide"
              data-testid="asset-archived-badge"
            >
              <ShellArchiveIcon className="h-2.5 w-2.5" />
              {i18nRich("Archived")}
            </span>
          )}
          {asset.staleness === "stale" && (
            <span
              className="inline-flex shrink-0 items-center gap-1 rounded-full border border-amber-500/30 bg-amber-500/10 px-1.5 py-px text-caption font-medium uppercase tracking-wide text-amber-400"
              data-testid="asset-stale-badge"
              title={i18nT(
                "An upstream asset materialized more recently than this one. Contents may not reflect the latest inputs.",
              )}
              aria-label={i18nT(
                "Stale — an upstream asset materialized more recently than this one",
              )}
            >
              <ShellAlertTriangleIcon className="h-2.5 w-2.5" aria-hidden />
              {i18nRich("Stale")}
            </span>
          )}
          {asset.staleness === "upstream_pending" && (
            <UpstreamPendingBadge asset={asset} />
          )}
        </div>
        <div className="text-muted-foreground flex w-full min-w-0 items-center gap-1.5 text-caption">
          <KindLabel asset={asset} />
          <Dot />
          <span className="tabular-nums" data-testid="asset-row-updated">
            {formatRelative(asset.updated_at)}
          </span>
          {sizeText && (
            <>
              <Dot />
              <span className="tabular-nums" data-testid="asset-row-size">
                {sizeText}
              </span>
            </>
          )}
          {asset.kind === "entity" && (asset.merged_record_count ?? 1) > 1 && (
            <>
              <Dot />
              <span
                className="tabular-nums"
                data-testid="asset-row-record-count"
              >
                {i18nRich("{value0} records", {
                  value0:
                    asset.merged_record_count!.toLocaleString(
                      getActiveLocale(),
                    ),
                })}
              </span>
            </>
          )}
        </div>
      </button>

      {(asset.tags.length > 0 || (onAddTag && asset.project_id)) && (
        <div
          className="hidden shrink-0 items-center gap-1 lg:flex"
          data-testid="asset-tag-row"
        >
          {asset.tags.slice(0, 3).map((t) => (
            <TagChip
              key={t.label}
              tag={t}
              compact
              onRemove={
                onRemoveTag ? () => void onRemoveTag(asset, t.label) : undefined
              }
            />
          ))}
          {asset.tags.length > 3 && (
            <span className="text-muted-foreground text-caption">
              +{asset.tags.length - 3}
            </span>
          )}
          {onAddTag && asset.project_id && (
            <div
              // Hover-only "+ Tag" affordance: keeps dense rows clean
              // for non-tagging workflows while preserving the inline
              // edit path. Disappears entirely when collapsed.
              className="opacity-0 transition-opacity group-hover:opacity-100"
            >
              {tagEditorRequested ? (
                <Suspense fallback={<TagEditorButton disabled />}>
                  <LazyTagEditor
                    projectId={asset.project_id}
                    existingLabels={asset.tags.map((t) => t.label)}
                    onAdd={(label, color) => onAddTag(asset, label, color)}
                    compact
                    autoOpen
                  />
                </Suspense>
              ) : (
                <TagEditorButton onClick={() => setTagEditorRequested(true)} />
              )}
            </div>
          )}
        </div>
      )}

      <LiveAssetButton asset={asset} onToggle={onToggleLive} />

      {actionMenuRequested ? (
        <Suspense fallback={<AssetRowActionButton disabled />}>
          <LazyAssetRowActions
            asset={asset}
            open={actionMenuOpen}
            pinned={pinned}
            onOpenChange={setActionMenuOpen}
            onRename={onRename}
            onDelete={onDelete}
            onPublish={onPublish}
            onArchive={onArchive}
            onRestore={onRestore}
            onPin={onPin}
            onUnpin={onUnpin}
          />
        </Suspense>
      ) : (
        <AssetRowActionButton
          onClick={() => {
            setActionMenuRequested(true);
            setActionMenuOpen(true);
          }}
        />
      )}
    </div>
  );
}

function AssetRowActionButton({
  disabled = false,
  onClick,
}: {
  disabled?: boolean;
  onClick?: () => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <Button
      type="button"
      variant="ghost"
      size="icon"
      aria-label={i18nT("More actions")}
      disabled={disabled}
      onClick={(event) => {
        event.stopPropagation();
        onClick?.();
      }}
      className="text-muted-foreground hover:text-foreground h-7 w-7 opacity-0 transition group-hover:opacity-100 data-[state=open]:opacity-100"
      data-testid="asset-row-menu"
    >
      <ShellDotsVerticalIcon className="h-4 w-4" />
    </Button>
  );
}

function TagEditorButton({
  disabled = false,
  onClick,
}: {
  disabled?: boolean;
  onClick?: () => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <button
      type="button"
      onClick={(event) => {
        event.stopPropagation();
        onClick?.();
      }}
      disabled={disabled}
      data-testid="tag-editor-open"
      className="text-muted-foreground hover:text-foreground inline-flex items-center gap-1 rounded-full border border-dashed px-1.5 py-0.5 text-caption font-medium transition-colors disabled:opacity-60"
    >
      {i18nT("+ Tag")}
    </button>
  );
}

/** Inline kind label: small colored dot + display name. Replaces the
 * old pill badge — cleaner inside the meta strip and lets the asset
 * name carry the visual weight on the primary line. */
function KindLabel({ asset }: { asset: AssetDescriptor }) {
  const { t: i18nT } = useI18n();
  const meta = getAssetKindMeta(asset.kind);
  const displayName =
    asset.kind === "entity" && asset.entity_type
      ? `${i18nT(meta.displayName)} · ${asset.entity_type}`
      : meta.displayName;
  return (
    <span
      className={cn(
        "inline-flex shrink-0 items-center gap-1.5 font-medium",
        meta.accentTextClass,
      )}
      data-testid="asset-kind-label"
    >
      <span
        className="h-1.5 w-1.5 rounded-full bg-current"
        aria-hidden="true"
      />
      <span>{i18nT(displayName)}</span>
    </span>
  );
}

function Dot() {
  return (
    <span className="text-muted-foreground/40" aria-hidden="true">
      ·
    </span>
  );
}
