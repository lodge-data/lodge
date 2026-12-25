import { useEditorSession } from "@/hooks/useEditorSession";
import { IconLoader2, IconUpload } from "@tabler/icons-react";
import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import type {
  WorkspaceManifestEntry,
  WorkspaceMaterializationTarget,
} from "./manifestApi";
import {
  defaultMaterializationTarget,
  materializationModeLabel,
  materializeWorkspaceTarget,
  normalizeMaterializationMode,
  type WorkspaceMaterializationMode,
  type WorkspaceMaterializationOutcome,
} from "./materializationApi";
import { defineSourceText, useI18n } from "@/lib/i18n";
import { CreateDestinationField } from "@/modules/library/CreateDestinationField";
import { useCreateDestination } from "@/modules/library/createDestination";

const MAX_CREATED_ASSET_TITLE_LENGTH = 1024;

interface WorkspaceMaterializeButtonProps {
  entry: WorkspaceManifestEntry | null;
  projectId?: string;
  workspaceKind: string;
  workspaceId: string;
  workspaceName: string;
  onMaterialized?: (outcome: WorkspaceMaterializationOutcome) => void;
  iconOnly?: boolean;
  beforeMaterialize?: () => Promise<void>;
}

export function WorkspaceMaterializeButton({
  entry,
  projectId,
  workspaceKind,
  workspaceId,
  workspaceName,
  onMaterialized,
  iconOnly = false,
  beforeMaterialize,
}: WorkspaceMaterializeButtonProps) {
  const { t: i18nT } = useI18n();
  const targets = useMemo(
    () =>
      (entry?.materialization_targets ?? []).filter(
        (target) => target.registry_materializer,
      ),
    [entry?.materialization_targets],
  );
  const defaultTarget = useMemo(
    () => defaultMaterializationTarget(targets),
    [targets],
  );
  const [open, setOpen] = useState(false);
  const [selectedAssetKind, setSelectedAssetKind] = useState<string | null>(
    defaultTarget?.asset_kind ?? null,
  );
  const selectedTarget =
    targets.find((target) => target.asset_kind === selectedAssetKind) ??
    defaultTarget;
  const modes = useMemo(() => modesForTarget(selectedTarget), [selectedTarget]);
  const [selectedMode, setSelectedMode] =
    useState<WorkspaceMaterializationMode>(
      normalizeMaterializationMode(defaultTarget?.default_mode ?? ""),
    );
  const [assetTitle, setAssetTitle] = useState(workspaceName);
  const [submitting, setSubmitting] = useState(false);
  const [createdAssetPath, setCreatedAssetPath] = useState<string | null>(null);
  const destination = useCreateDestination(
    projectId,
    undefined,
    open && selectedMode === "create_asset",
  );

  useEditorSession(open, JSON.stringify([projectId, workspaceKind, workspaceId]), () => {
    setSelectedAssetKind(defaultTarget?.asset_kind ?? null);
    setSelectedMode(normalizeMaterializationMode(defaultTarget?.default_mode ?? ""));
    setAssetTitle(workspaceName);
    setCreatedAssetPath(null);
  });

  if (!entry?.mutating || targets.length === 0 || !selectedTarget) return null;

  const createAsset = selectedMode === "create_asset";
  const trimmedAssetTitle = assetTitle.trim();
  const titleTooLong =
    createAsset && trimmedAssetTitle.length > MAX_CREATED_ASSET_TITLE_LENGTH;
  const canSubmit =
    !submitting &&
    selectedTarget !== null &&
    !titleTooLong &&
    (!createAsset || destination.folder !== null);

  async function submit() {
    if (!selectedTarget || !canSubmit) return;
    setSubmitting(true);
    try {
      await beforeMaterialize?.();
      const options: Record<string, unknown> = {};
      if (createAsset && trimmedAssetTitle) {
        options.title = trimmedAssetTitle;
      }
      const outcome = await materializeWorkspaceTarget({
        workspaceKind,
        workspaceId,
        target: selectedTarget,
        targetMode: selectedMode,
        options,
        folderId: createAsset ? destination.folder?.id : undefined,
      });
      toast.success(successMessage(selectedTarget, outcome));
      onMaterialized?.(outcome);
      const assetPath = materializedAssetPath(projectId, outcome);
      if (assetPath) {
        setCreatedAssetPath(assetPath);
      } else {
        setOpen(false);
      }
    } catch (error) {
      toast.error(
        error instanceof Error
          ? error.message
          : i18nT("Materialization failed"),
      );
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <>
      <Button
        type="button"
        variant="outline"
        size="sm"
        onClick={() => setOpen(true)}
        data-testid="hub-materialize-button"
        aria-label={i18nT("Materialize")}
        title={i18nT("Materialize")}
      >
        <IconUpload className="h-3.5 w-3.5" />
        {iconOnly ? (
          <span className="sr-only">{i18nT("Materialize")}</span>
        ) : (
          i18nT("Materialize")
        )}
      </Button>
      <Dialog
        open={open}
        onOpenChange={(nextOpen) => !submitting && setOpen(nextOpen)}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{i18nT("Materialize workspace")}</DialogTitle>
            <DialogDescription>
              {i18nT("Write the current workspace state to a primitive asset.")}
            </DialogDescription>
          </DialogHeader>
          <div className="grid gap-4">
            {targets.length > 1 ? (
              <label className="grid gap-1.5 text-sm">
                <span className="font-medium">{i18nT("Target")}</span>
                <select
                  className="border-input bg-background h-9 w-full rounded-md border px-3 text-sm shadow-xs outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50"
                  value={selectedTarget.asset_kind}
                  onChange={(event) => {
                    const target = targets.find((item) => item.asset_kind === event.target.value);
                    setSelectedAssetKind(event.target.value);
                    setSelectedMode(normalizeMaterializationMode(target?.default_mode ?? ""));
                  }}
                  disabled={submitting}
                >
                  {targets.map((target) => (
                    <option key={target.asset_kind} value={target.asset_kind}>
                      {target.label}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}
            <div className="border-border rounded-md border p-3">
              <div className="text-sm font-medium">{selectedTarget.label}</div>
              {selectedTarget.description ? (
                <p className="text-muted-foreground mt-1 text-xs leading-5">
                  {selectedTarget.description}
                </p>
              ) : null}
            </div>
            {modes.length > 1 ? (
              <label className="grid gap-1.5 text-sm">
                <span className="font-medium">{i18nT("Mode")}</span>
                <select
                  className="border-input bg-background h-9 w-full rounded-md border px-3 text-sm shadow-xs outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50"
                  value={selectedMode}
                  onChange={(event) =>
                    setSelectedMode(
                      normalizeMaterializationMode(event.target.value),
                    )
                  }
                  disabled={submitting}
                >
                  {modes.map((mode) => (
                    <option key={mode} value={mode}>
                      {materializationModeLabel(mode)}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}
            {createAsset ? (
              <label className="grid gap-1.5 text-sm">
                <span className="font-medium">{i18nT("Name")}</span>
                <Input
                  value={assetTitle}
                  onChange={(event) => setAssetTitle(event.target.value)}
                  disabled={submitting}
                  maxLength={MAX_CREATED_ASSET_TITLE_LENGTH + 1}
                  aria-invalid={titleTooLong}
                />
                {titleTooLong ? (
                  <span className="text-destructive text-xs">
                    {i18nT("Name must be 1024 characters or fewer.")}
                  </span>
                ) : null}
              </label>
            ) : null}
            {createAsset && projectId ? (
              <CreateDestinationField
                projectId={projectId}
                destination={destination}
                disabled={submitting}
              />
            ) : null}
            {createdAssetPath ? (
              <div
                className="border-border bg-muted/35 rounded-md border p-3 text-sm"
                role="status"
              >
                <div className="font-medium">
                  {i18nT("{value0} created", { value0: selectedTarget.label })}
                </div>
                <p className="text-muted-foreground mt-1 text-xs leading-5">
                  {i18nT(
                    "Open the created asset to inspect, download, share, or trace its provenance.",
                  )}
                </p>
              </div>
            ) : null}
          </div>
          <DialogFooter>
            <Button
              type="button"
              variant="ghost"
              onClick={() => setOpen(false)}
              disabled={submitting}
            >
              {createdAssetPath ? i18nT("Close") : i18nT("Cancel")}
            </Button>
            {createdAssetPath ? (
              <Button asChild type="button">
                <Link to={createdAssetPath}>{i18nT("Open created asset")}</Link>
              </Button>
            ) : (
              <Button type="button" onClick={submit} disabled={!canSubmit}>
                {submitting ? (
                  <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <IconUpload className="h-3.5 w-3.5" />
                )}
                {submitting ? i18nT("Materializing...") : i18nT("Materialize")}
              </Button>
            )}
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}

(WorkspaceMaterializeButton as { displayName?: string }).displayName =
  "WorkspaceMaterializeButton";

function materializedAssetPath(
  projectId: string | undefined,
  outcome: WorkspaceMaterializationOutcome,
): string | null {
  if (!projectId) return null;
  if (outcome.asset_kind === "document") {
    return `/projects/${projectId}/documents/${outcome.asset_id}`;
  }
  if (outcome.asset_kind === "datatable") {
    return `/projects/${projectId}/tables/${outcome.asset_id}`;
  }
  return null;
}

function modesForTarget(
  target: WorkspaceMaterializationTarget | null,
): WorkspaceMaterializationMode[] {
  if (!target) return [];
  const seen = new Set<WorkspaceMaterializationMode>();
  for (const mode of target.modes) {
    seen.add(normalizeMaterializationMode(mode));
  }
  return [...seen];
}

function successMessage(
  target: WorkspaceMaterializationTarget,
  outcome: WorkspaceMaterializationOutcome,
): string {
  if (outcome.target_mode === "create_asset") {
    return defineSourceText("{value0} created.", { value0: target.label });
  }
  if (typeof outcome.row_count === "number") {
    return defineSourceText(
      "Committed {rowCount, plural, one {# row} other {# rows}} to {target}.",
      { rowCount: outcome.row_count, target: target.label },
    );
  }
  return defineSourceText("{value0} materialized.", { value0: target.label });
}
