import { useCallback, useMemo, useState } from "react";
import type { Dispatch, SetStateAction } from "react";
import { toast } from "sonner";
import {
  deleteWorkspaceByKind,
  publicationSourceForWorkspaceKind,
  type PublicationSourceType,
  type WorkspaceArtifact,
} from "@/modules/publishing/api";
import {
  archiveAsset,
  createAssetTag,
  deleteAssetTagByLabel,
  fetchAssetDependencyImpact,
  restoreAsset,
  type AssetDescriptor,
} from "@/modules/workspace/api";
import { getAssetKindMeta } from "@/modules/workspace/assetKindMeta";
import { selectionKey } from "@/modules/workspace/format";
import { dependencyDescription } from "@/modules/workspace/projectWorkspaceDependencyImpact";
import { runBulkAssetMutations } from "@/modules/workspace/bulkAssetMutations";
import type { LoadState } from "@/modules/workspace/projectWorkspaceState";
import { useConfirm } from "@/providers/ConfirmProvider";
import { useI18n } from "@/lib/i18n";
import { defineText } from "@/lib/i18n";

/** Max concurrent dependency-impact preview requests during a bulk action. */
const BULK_PREVIEW_CONCURRENCY = 6;
interface BulkActionProgress {
  label: string;
  completed: number;
  total: number;
}

export interface WorkspacePublishTarget {
  sourceType: PublicationSourceType;
  sourceId: string;
  sourceName: string;
}

function asWorkspaceArtifact(asset: AssetDescriptor): WorkspaceArtifact | null {
  const meta = getAssetKindMeta(asset.kind);
  if (!meta.chatKind) return null;
  return {
    kind: meta.chatKind,
    id: asset.id,
    name: asset.name,
    subtitle: null,
    updated_at: asset.updated_at,
    raw: asset,
  };
}

export function useProjectWorkspaceAssetActions({
  state,
  setState,
  selection,
  clearSelection,
  reload,
}: {
  state: LoadState;
  setState: Dispatch<SetStateAction<LoadState>>;
  selection: Set<string>;
  clearSelection: () => void;
  reload: () => void;
}) {
  const { t: i18nT } = useI18n();
  const confirm = useConfirm();
  const [renameTarget, setRenameTarget] = useState<WorkspaceArtifact | null>(
    null,
  );
  const [publishTarget, setPublishTarget] =
    useState<WorkspacePublishTarget | null>(null);
  const [bulkDeleting, setBulkDeleting] = useState(false);
  const [bulkArchiving, setBulkArchiving] = useState(false);
  const [bulkProgress, setBulkProgress] = useState<BulkActionProgress | null>(
    null,
  );

  const handleRename = useCallback((asset: AssetDescriptor) => {
    const artifact = asWorkspaceArtifact(asset);
    if (artifact) setRenameTarget(artifact);
  }, []);

  const handlePublish = useCallback(
    async (asset: AssetDescriptor) => {
      const chatKind = getAssetKindMeta(asset.kind).chatKind;
      const sourceType = publicationSourceForWorkspaceKind(chatKind);
      if (sourceType) {
        setPublishTarget({
          sourceType,
          sourceId: asset.id,
          sourceName: asset.name,
        });
        return;
      }
      toast.error(i18nT("This workspace can't be published yet."));
    },
    [i18nT],
  );

  const handleDelete = useCallback(
    async (asset: AssetDescriptor) => {
      const artifact = asWorkspaceArtifact(asset);
      if (!artifact) return;
      const isPub = artifact.kind === "publication";
      let description: string;
      try {
        description = await dependencyDescription(
          asset,
          "delete",
          isPub
            ? i18nT(
                "This removes the snapshot from the gallery. Anyone viewing it will lose access.",
              )
            : i18nT(
                "This is permanent. Chats currently open against this workspace will error.",
              ),
          i18nT,
        );
      } catch {
        return;
      }
      const ok = await confirm({
        title: isPub
          ? defineText("Unpublish artifact?")
          : defineText("Delete {value0}?", { value0: artifact.kind }),
        description,
      });
      if (!ok) return;
      try {
        await deleteWorkspaceByKind(artifact.kind, artifact.id);
        toast.success(isPub ? i18nT("Unpublished") : i18nT("Deleted"));
        reload();
      } catch (err) {
        toast.error(
          err instanceof Error ? err.message : i18nT("Delete failed"),
        );
      }
    },
    [confirm, i18nT, reload],
  );

  const bulkDeletable = useMemo(() => {
    if (state.status !== "ready") return [] as AssetDescriptor[];
    return state.assets.filter(
      (a) =>
        selection.has(selectionKey(a)) &&
        getAssetKindMeta(a.kind).chatKind !== null,
    );
  }, [state, selection]);

  const runBulkAssetAction = useCallback(
    async ({
      assets,
      impactAction,
      baseDescription,
      confirmTitle,
      confirmLabel,
      verb,
      pastVerb,
      progressLabel,
      setBusy,
      perform,
    }: {
      assets: AssetDescriptor[];
      impactAction: "delete" | "archive";
      baseDescription: string;
      confirmTitle: string;
      confirmLabel?: string;
      verb: string;
      pastVerb: string;
      progressLabel: string;
      setBusy: (busy: boolean) => void;
      perform: (asset: AssetDescriptor) => Promise<unknown>;
    }) => {
      setBusy(true);
      const ok = await confirm({
        title: confirmTitle,
        preparation: {
          initialDescription: i18nT(
            "Checking dependencies for {value0} assets…",
            { value0: assets.length },
          ),
          errorDescription: i18nT(
            "Lodge couldn't check dependency impact. Cancel and try again.",
          ),
          run: async (update, signal) => {
            // Each impact call walks lineage server-side, so select-all must not
            // fire them all at once.
            let impacted = 0;
            let checked = 0;
            for (let i = 0; i < assets.length; i += BULK_PREVIEW_CONCURRENCY) {
              const previews = await Promise.all(
                assets
                  .slice(i, i + BULK_PREVIEW_CONCURRENCY)
                  .map((asset) =>
                    fetchAssetDependencyImpact(
                      asset.kind,
                      asset.id,
                      impactAction,
                      signal,
                    ),
                  ),
              );
              impacted += previews.reduce(
                (sum, preview) => sum + preview.downstream_summary.total_count,
                0,
              );
              checked += previews.length;
              update(
                i18nT("Checking dependencies: {value0} of {value1}", {
                  value0: checked,
                  value1: assets.length,
                }),
              );
            }
            return impacted > 0
              ? `${baseDescription}\n${i18nT(
                  "{count, plural, one {# downstream asset may be affected.} other {# downstream assets may be affected.}}",
                  { count: impacted },
                )}`
              : baseDescription;
          },
        },
        ...(confirmLabel ? { confirmLabel, variant: "destructive" } : {}),
      });
      if (!ok) {
        setBusy(false);
        return;
      }
      setBulkProgress({
        label: progressLabel,
        completed: 0,
        total: assets.length,
      });
      const {
        succeeded: okCount,
        failed: failCount,
        firstError,
      } = await runBulkAssetMutations(assets, perform, (completed) => {
        setBulkProgress({
          label: progressLabel,
          completed,
          total: assets.length,
        });
      });
      setBusy(false);
      setBulkProgress(null);
      if (okCount > 0) {
        toast.success(
          i18nT("{verb} {count, plural, one {# asset} other {# assets}}", {
            verb: pastVerb,
            count: okCount,
          }),
        );
      }
      if (failCount > 0) {
        const suffix = firstError ? `: ${firstError}` : "";
        toast.error(
          i18nT(
            "Failed to {verb} {count, plural, one {# asset} other {# assets}}{suffix}",
            {
              verb,
              count: failCount,
              suffix,
            },
          ),
        );
      }
      clearSelection();
      reload();
    },
    [clearSelection, confirm, i18nT, reload],
  );

  const handleBulkDelete = useCallback(async () => {
    if (bulkDeleting || bulkDeletable.length === 0) return;
    await runBulkAssetAction({
      assets: bulkDeletable,
      impactAction: "delete",
      baseDescription: i18nT(
        "This is permanent. Publications in the selection will be unpublished. Chats currently open against deleted workspaces will error.",
      ),
      confirmTitle: i18nT(
        "{count, plural, one {Delete # asset?} other {Delete # assets?}}",
        { count: bulkDeletable.length },
      ),
      verb: i18nT("delete"),
      pastVerb: i18nT("Deleted"),
      progressLabel: i18nT("Deleting"),
      setBusy: setBulkDeleting,
      perform: (asset) =>
        deleteWorkspaceByKind(getAssetKindMeta(asset.kind).chatKind!, asset.id),
    });
  }, [bulkDeletable, bulkDeleting, i18nT, runBulkAssetAction]);

  // Archive is polymorphic over every registered asset kind (unlike delete,
  // which needs a chat kind), so the archivable set is simply every selected
  // asset that is not already archived.
  const bulkArchivable = useMemo(() => {
    if (state.status !== "ready") return [] as AssetDescriptor[];
    return state.assets.filter(
      (a) => selection.has(selectionKey(a)) && a.archived_at === null,
    );
  }, [state, selection]);

  const handleBulkArchive = useCallback(async () => {
    if (bulkArchiving || bulkArchivable.length === 0) return;
    await runBulkAssetAction({
      assets: bulkArchivable,
      impactAction: "archive",
      baseDescription: i18nT(
        "Archived assets are hidden by default but can be restored.",
      ),
      confirmTitle: i18nT(
        "{count, plural, one {Archive # asset?} other {Archive # assets?}}",
        { count: bulkArchivable.length },
      ),
      confirmLabel: i18nT("Archive"),
      verb: i18nT("archive"),
      pastVerb: i18nT("Archived"),
      progressLabel: i18nT("Archiving"),
      setBusy: setBulkArchiving,
      perform: (asset) => archiveAsset(asset.kind, asset.id),
    });
  }, [bulkArchivable, bulkArchiving, i18nT, runBulkAssetAction]);

  const applyTagMutation = useCallback(
    (
      assetId: string,
      kind: string,
      mutate: (tags: AssetDescriptor["tags"]) => AssetDescriptor["tags"],
    ) => {
      setState((prev) => {
        if (prev.status !== "ready") return prev;
        const next = prev.assets.map((a) =>
          a.id === assetId && a.kind === kind
            ? { ...a, tags: mutate(a.tags) }
            : a,
        );
        return {
          status: "ready",
          data: prev.data,
          assets: next,
          refreshing: prev.refreshing,
        };
      });
    },
    [setState],
  );

  const handleAddTag = useCallback(
    async (asset: AssetDescriptor, label: string, color?: string) => {
      if (!asset.project_id) return;
      const trimmed = label.trim();
      if (!trimmed) return;
      if (asset.tags.some((tag) => tag.label === trimmed)) return;
      applyTagMutation(asset.id, asset.kind, (tags) => [
        ...tags,
        { label: trimmed, color: color ?? null },
      ]);
      try {
        const created = await createAssetTag(asset.project_id, {
          asset_kind: asset.kind,
          asset_id: asset.id,
          label: trimmed,
          color,
        });
        applyTagMutation(asset.id, asset.kind, (tags) =>
          tags.map((t) =>
            t.label === trimmed
              ? { label: created.label, color: created.color }
              : t,
          ),
        );
      } catch (err) {
        applyTagMutation(asset.id, asset.kind, (tags) =>
          tags.filter((t) => t.label !== trimmed),
        );
        toast.error(
          err instanceof Error ? err.message : i18nT("Failed to add tag"),
        );
      }
    },
    [applyTagMutation, i18nT],
  );

  const handleRemoveTag = useCallback(
    async (asset: AssetDescriptor, label: string) => {
      if (!asset.project_id) return;
      const prevIndex = asset.tags.findIndex((t) => t.label === label);
      if (prevIndex < 0) return;
      const prevTag = asset.tags[prevIndex];
      applyTagMutation(asset.id, asset.kind, (tags) =>
        tags.filter((t) => t.label !== label),
      );
      try {
        await deleteAssetTagByLabel(
          asset.project_id,
          asset.kind,
          asset.id,
          label,
        );
      } catch (err) {
        applyTagMutation(asset.id, asset.kind, (tags) => {
          const next = [...tags];
          next.splice(prevIndex, 0, prevTag);
          return next;
        });
        toast.error(
          err instanceof Error ? err.message : i18nT("Failed to remove tag"),
        );
      }
    },
    [applyTagMutation, i18nT],
  );

  const handleArchiveToggle = useCallback(
    async (asset: AssetDescriptor, action: "archive" | "restore") => {
      let description: string;
      try {
        description = await dependencyDescription(
          asset,
          action,
          action === "archive"
            ? i18nT(
                "Archived assets are hidden by default but can be restored.",
              )
            : i18nT("The asset will return to normal workspace lists."),
          i18nT,
        );
      } catch {
        return;
      }
      const ok = await confirm({
        title: defineText("{value0} {value1}?", {
          value0: action === "archive" ? "Archive" : "Restore",
          value1: asset.name,
        }),
        description,
        confirmLabel:
          action === "archive" ? defineText("Archive") : defineText("Restore"),
        variant: action === "archive" ? "destructive" : "default",
      });
      if (!ok) return;
      const call = action === "archive" ? archiveAsset : restoreAsset;
      try {
        await call(asset.kind, asset.id);
        toast.success(
          action === "archive" ? i18nT("Archived") : i18nT("Restored"),
        );
        reload();
      } catch (err) {
        toast.error(
          err instanceof Error
            ? err.message
            : i18nT("Failed to {value0}", { value0: action }),
        );
      }
    },
    [confirm, i18nT, reload],
  );

  const handleArchive = useCallback(
    (asset: AssetDescriptor) => handleArchiveToggle(asset, "archive"),
    [handleArchiveToggle],
  );
  const handleRestore = useCallback(
    (asset: AssetDescriptor) => handleArchiveToggle(asset, "restore"),
    [handleArchiveToggle],
  );

  return {
    renameTarget,
    setRenameTarget,
    publishTarget,
    setPublishTarget,
    bulkDeleting,
    bulkDeletable,
    bulkArchiving,
    bulkArchivable,
    bulkActionStatus: bulkProgress
      ? i18nT("{value0}: {value1} of {value2}", {
          value0: bulkProgress.label,
          value1: bulkProgress.completed,
          value2: bulkProgress.total,
        })
      : null,
    handleRename,
    handlePublish,
    handleDelete,
    handleBulkDelete,
    handleBulkArchive,
    handleAddTag,
    handleRemoveTag,
    handleArchive,
    handleRestore,
  };
}
