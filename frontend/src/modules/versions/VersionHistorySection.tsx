import { IconArrowsDiff } from "@tabler/icons-react";
import { useEffect, useState, type ReactNode } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { AssetInfoSection } from "@/modules/asset-info/AssetInfoLayout";
import { SnapshotView } from "./VersionSnapshotView";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Disclosure } from "@/components/ui/disclosure";
import { Input } from "@/components/ui/input";
import {
  type AssetVersionRead,
  type AssetVersionSummary,
  type VersionedAssetKind,
  createVersion,
  getVersion,
  listVersions,
  restoreVersion,
} from "@/modules/versions/api";
import { VersionDiffDialog } from "@/modules/versions/VersionDiffDialog";
import {
  defineSourceText,
  useI18n,
  defineText,
  getActiveLocale,
} from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

interface Props {
  /** Discriminator for the polymorphic asset; routes the API
   * client at the right endpoint family. */
  kind: VersionedAssetKind;
  /** Asset ID for the selected versioned kind. */
  assetId: string | undefined;
  allowSnapshotNow?: boolean;
  allowRestore?: boolean;
  allowDiff?: boolean;
  reloadKey?: number;
  className?: string;
  onRestored?: (restored: unknown) => void;
  highlightedVersionId?: string | null;
  renderVersionActions?: (version: AssetVersionSummary) => ReactNode;
}

type ListState =
  | { status: "loading" }
  | { status: "ready"; versions: AssetVersionSummary[] }
  | { status: "error"; message: LocalizedText };

/** Snapshot history for one asset, dropped onto its info page.
 *
 * Newest-first list; each row opens a modal with the full snapshot
 * payload as pretty JSON. "Snapshot now" pins a manual version with
 * an optional label. Hides nothing — even an empty history shows the
 * card so the user knows the feature exists. */
export function VersionHistorySection({
  kind,
  assetId,
  allowSnapshotNow = true,
  allowRestore = true,
  allowDiff = true,
  reloadKey: externalReloadKey = 0,
  className,
  onRestored,
  highlightedVersionId = null,
  renderVersionActions,
}: Props) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const canRestore = allowRestore;
  const [state, setState] = useState<ListState>({ status: "loading" });
  const [open, setOpen] = useState<AssetVersionSummary | null>(null);
  const [snapshotState, setSnapshotState] = useState<
    | { status: "idle" }
    | { status: "loading" }
    | { status: "ready"; row: AssetVersionRead }
    | { status: "error"; message: LocalizedText }
  >({ status: "idle" });
  const [snapDialogOpen, setSnapDialogOpen] = useState(false);
  const [snapError, setSnapError] = useState<string | null>(null);
  const [labelInput, setLabelInput] = useState("");
  const [creating, setCreating] = useState(false);
  const [restoring, setRestoring] = useState(false);
  const [restoreError, setRestoreError] = useState<string | null>(null);
  const [diffPair, setDiffPair] = useState<{
    beforeId: string;
    afterId: string;
  } | null>(null);
  // Bump after a successful snapshot to re-trigger the list
  // effect. Avoids a separate ``reload()`` path that would need
  // its own stale-response guard.
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    if (!assetId) return;
    let cancelled = false;
    setState({ status: "loading" });
    listVersions(kind, assetId, { limit: 50 })
      .then((versions) => {
        if (!cancelled) setState({ status: "ready", versions });
      })
      .catch((err) => {
        if (!cancelled)
          setState({
            status: "error",
            message:
              err instanceof Error
                ? err.message
                : defineText("Failed to load versions"),
          });
      });
    return () => {
      cancelled = true;
    };
  }, [kind, assetId, reloadKey, externalReloadKey]);

  // Fetch the full snapshot when the user clicks a row. Lazy so a
  // long timeline doesn't pay for snapshots the user never opens.
  useEffect(() => {
    if (!open || !assetId) {
      setSnapshotState({ status: "idle" });
      return;
    }
    let cancelled = false;
    setSnapshotState({ status: "loading" });
    getVersion(kind, assetId, open.id)
      .then((row) => {
        if (!cancelled) setSnapshotState({ status: "ready", row });
      })
      .catch((err) => {
        if (!cancelled)
          setSnapshotState({
            status: "error",
            message:
              err instanceof Error
                ? err.message
                : defineText("Failed to load snapshot"),
          });
      });
    return () => {
      cancelled = true;
    };
  }, [open, kind, assetId]);

  const handleRestore = async () => {
    if (!assetId || !open || restoring) return;
    setRestoring(true);
    setRestoreError(null);
    try {
      const restored = await restoreVersion(kind, assetId, open.id);
      onRestored?.(restored);
      // Close the dialog + reload the list so the fresh
      // post-restore snapshot (labeled restored_from_v{N}) shows
      // up at the top.
      setOpen(null);
      setReloadKey((k) => k + 1);
    } catch (err) {
      setRestoreError(
        err instanceof Error ? err.message : defineSourceText("Restore failed"),
      );
    } finally {
      setRestoring(false);
    }
  };

  const handleSnapshotNow = async () => {
    if (!assetId || creating) return;
    setCreating(true);
    setSnapError(null);
    try {
      await createVersion(kind, assetId, {
        label: labelInput.trim() || null,
      });
      setLabelInput("");
      setSnapDialogOpen(false);
      // Trigger a re-fetch via the list effect's dep on
      // ``reloadKey``. Cleaner than calling listVersions a
      // second time (which would need its own cancelled guard).
      setReloadKey((k) => k + 1);
    } catch (err) {
      // Scope the error to the snapshot dialog — clobbering the
      // list state would erase a successfully-loaded history
      // behind a transient POST failure.
      setSnapError(
        err instanceof Error
          ? err.message
          : defineSourceText("Failed to snapshot"),
      );
    } finally {
      setCreating(false);
    }
  };

  if (!assetId) return null;

  return (
    <div className={className ?? "min-w-0"}>
      <AssetInfoSection
        title={i18nT("Version history")}
        data-testid="version-history-section"
        action={
          allowSnapshotNow ? (
            <Button
              size="sm"
              variant="outline"
              onClick={() => setSnapDialogOpen(true)}
              data-testid="version-snapshot-now"
            >
              {i18nT("Snapshot now")}
            </Button>
          ) : null
        }
      >
        {state.status === "loading" && (
          <p className="text-muted-foreground text-sm">{i18nT("Loading…")}</p>
        )}
        {state.status === "error" && (
          <p
            className="text-destructive text-sm"
            data-testid="version-history-error"
          >
            {i18nT(state.message)}
          </p>
        )}
        {state.status === "ready" && state.versions.length === 0 && (
          <p
            className="text-muted-foreground text-sm"
            data-testid="version-history-empty"
          >
            {i18nT('No snapshots yet. Use "Snapshot now" to pin one.')}
          </p>
        )}
        {state.status === "ready" && state.versions.length > 0 && (
          <ul
            className="divide-y divide-border"
            data-testid="version-history-list"
          >
            {state.versions.map((v, idx) => {
              // List is sorted newest-first, so the "previous"
              // version is the NEXT item in the array. Oldest
              // version has no previous → button disabled.
              const prev = state.versions[idx + 1];
              return (
                <li
                  key={v.id}
                  data-testid={`version-row-${v.version_number}`}
                  className="min-w-0 py-2 hover:bg-surface-hover"
                >
                  <button
                    type="button"
                    onClick={() => setOpen(v)}
                    className="grid w-full min-w-0 gap-1 text-left sm:grid-cols-[minmax(0,1fr)_auto]"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="flex min-w-0 items-center gap-2">
                        <span className="font-medium text-sm">
                          {i18nRich("v {value0}", {
                            value0: v.version_number,
                          })}
                        </span>
                        {highlightedVersionId === v.id && (
                          <Badge
                            variant="secondary"
                            className="bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                          >
                            {i18nT("Published")}
                          </Badge>
                        )}
                      </span>
                      <span className="flex min-w-0 items-center gap-2">
                        {v.label && (
                          <span className="text-muted-foreground inline-flex min-w-0 items-center gap-1 text-xs">
                            <span className="truncate">{v.label}</span>
                          </span>
                        )}
                      </span>
                    </div>
                    <div className="self-center text-xs tabular-nums text-muted-foreground">
                      {new Date(v.created_at).toLocaleString(getActiveLocale())}
                    </div>
                  </button>
                  {(renderVersionActions || (allowDiff && prev)) && (
                    <div className="mt-1.5 flex flex-wrap justify-end gap-1.5">
                      {renderVersionActions?.(v)}
                      {allowDiff && prev && (
                        <Button
                          size="sm"
                          variant="ghost"
                          className="max-w-full whitespace-normal text-left"
                          onClick={(e) => {
                            // Don't trigger the outer button's
                            // ``setOpen(v)`` when the compare
                            // click lands inside the row.
                            e.stopPropagation();
                            setDiffPair({ beforeId: prev.id, afterId: v.id });
                          }}
                          data-testid={`version-compare-${v.version_number}`}
                        >
                          <IconArrowsDiff className="mr-1 h-3 w-3" />
                          {i18nRich("Compare with v {value0}", {
                            value0: prev.version_number,
                          })}
                        </Button>
                      )}
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </AssetInfoSection>

      {/* Detail modal */}
      <Dialog
        open={open !== null}
        onOpenChange={(isOpen) => {
          if (!isOpen) {
            setOpen(null);
            setRestoreError(null);
          }
        }}
      >
        <DialogContent
          className="max-w-3xl"
          data-testid="version-detail-dialog"
        >
          <DialogHeader>
            <DialogTitle>
              {open
                ? i18nT("Version {value0}", { value0: open.version_number })
                : i18nT("Version")}
              {open?.label && (
                <span className="text-muted-foreground ml-2 text-sm font-normal">
                  · {open.label}
                </span>
              )}
            </DialogTitle>
            <DialogDescription className="sr-only">
              {i18nT(
                "Review this version snapshot and restore it if it should become the current workspace state.",
              )}
            </DialogDescription>
          </DialogHeader>
          {snapshotState.status === "loading" && (
            <p className="text-muted-foreground text-sm">
              {i18nT("Loading snapshot…")}
            </p>
          )}
          {snapshotState.status === "error" && (
            <p className="text-destructive text-sm">
              {i18nT(snapshotState.message)}
            </p>
          )}
          {snapshotState.status === "ready" && (
            <div
              className="max-h-[60vh] space-y-3 overflow-auto"
              data-testid="version-detail-snapshot"
            >
              <SnapshotView snapshot={snapshotState.row.snapshot} />
              <Disclosure
                summary={defineSourceText("Show raw snapshot (JSON)")}
              >
                <pre className="m-0 max-h-[40vh] overflow-auto rounded bg-background p-2 font-mono text-caption">
                  {JSON.stringify(snapshotState.row.snapshot, null, 2)}
                </pre>
              </Disclosure>
            </div>
          )}
          {restoreError && (
            <p
              className="text-destructive text-sm"
              data-testid="version-restore-error"
            >
              {restoreError}
            </p>
          )}
          <DialogFooter>
            <DialogClose asChild>
              <Button variant="outline" disabled={restoring}>
                {i18nT("Close")}
              </Button>
            </DialogClose>
            {canRestore && (
              <Button
                onClick={handleRestore}
                disabled={restoring || snapshotState.status !== "ready"}
                data-testid="version-restore-confirm"
              >
                {restoring
                  ? i18nT("Restoring…")
                  : i18nT("Restore this version")}
              </Button>
            )}
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Snapshot-now dialog */}
      <Dialog
        open={snapDialogOpen}
        onOpenChange={(o) => {
          setSnapDialogOpen(o);
          if (!o) setSnapError(null);
        }}
      >
        <DialogContent data-testid="version-snapshot-dialog">
          <DialogHeader>
            <DialogTitle>{i18nT("Pin a snapshot")}</DialogTitle>
            <DialogDescription className="sr-only">
              {i18nT(
                "Create a named version snapshot for the current asset state.",
              )}
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-2">
            <label className="text-muted-foreground text-xs">
              {i18nT("Optional label")}
            </label>
            <Input
              value={labelInput}
              onChange={(e) => setLabelInput(e.target.value)}
              placeholder={i18nT("e.g. pre-review")}
              maxLength={256}
              data-testid="version-snapshot-label"
            />
            {snapError && (
              <p
                className="text-destructive text-sm"
                data-testid="version-snapshot-error"
              >
                {snapError}
              </p>
            )}
          </div>
          <DialogFooter>
            <DialogClose asChild>
              <Button variant="outline" disabled={creating}>
                {i18nT("Cancel")}
              </Button>
            </DialogClose>
            <Button
              onClick={handleSnapshotNow}
              disabled={creating}
              data-testid="version-snapshot-confirm"
            >
              {creating ? i18nT("Snapshotting…") : i18nT("Snapshot")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <VersionDiffDialog
        kind={kind}
        assetId={assetId}
        beforeId={diffPair?.beforeId ?? null}
        afterId={diffPair?.afterId ?? null}
        onClose={() => setDiffPair(null)}
      />
    </div>
  );
}
