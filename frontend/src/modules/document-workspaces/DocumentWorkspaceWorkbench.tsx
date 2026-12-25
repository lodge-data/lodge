import {
  IconHistory,
  IconInfoCircle,
  IconDeviceFloppy,
} from "@tabler/icons-react";
import { useEffect, useRef, useState, type ComponentProps } from "react";
import { Link } from "react-router-dom";
import { toast } from "sonner";

import { ShellTooltip } from "@/components/layout/ShellSplitLayout";
import { Button } from "@/components/ui/button";
import { useProjectEntitlements } from "@/hooks/useProjectEntitlements";
import { useI18n } from "@/lib/i18n";
import { ManifestProvider } from "@/providers/ManifestProvider";
import { ActionTooltipGroup } from "@/modules/asset-info/AssetInfoActionTooltips";
import { BundleExportButton } from "@/modules/lineage/BundleExportButton";
import { CitationButton } from "@/modules/lineage/CitationButton";
import { VersionHistorySection } from "@/modules/versions/VersionHistorySection";
import { useWorkspaceEntry } from "@/modules/workspace/useManifest";
import { WorkspaceMaterializeButton } from "@/modules/workspace/WorkspaceMaterializeButton";
import { getDocumentWorkspace, type DocumentWorkspaceRead } from "./api";
import { CollaboraEditor } from "./CollaboraEditor";
import { DocumentWorkspaceLocationPanel } from "./DocumentWorkspaceLocationPanel";

type Props = Omit<
  ComponentProps<typeof CollaboraEditor>,
  "viewOnly" | "saveRef"
> & {
  showLocations?: boolean;
};

export function DocumentWorkspaceWorkbench(props: Props) {
  return (
    <ManifestProvider>
      <DocumentWorkspaceContent {...props} />
    </ManifestProvider>
  );
}

function DocumentWorkspaceContent({
  workspaceId,
  showLocations = false,
  ...editorProps
}: Props) {
  const { t: i18nT } = useI18n();
  const [workspace, setWorkspace] = useState<DocumentWorkspaceRead | null>(
    null,
  );
  const [error, setError] = useState<string | null>(null);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [reloadKey, setReloadKey] = useState(0);
  const [saving, setSaving] = useState(false);
  const saveRef = useRef<(() => Promise<void>) | null>(null);
  const entry = useWorkspaceEntry("document_workspace");
  const entitlements = useProjectEntitlements(workspace?.project_id);
  const canEdit = entitlements.has("asset.write.content");

  useEffect(() => {
    let cancelled = false;
    getDocumentWorkspace(workspaceId)
      .then((next) => {
        if (!cancelled) {
          setWorkspace(next);
          setError(null);
        }
      })
      .catch((cause: unknown) => {
        if (!cancelled)
          setError(
            cause instanceof Error
              ? cause.message
              : i18nT("Failed to load document workspace"),
          );
      });
    return () => {
      cancelled = true;
    };
  }, [workspaceId, i18nT]);

  async function save() {
    if (!saveRef.current)
      throw new Error(i18nT("Document editor is not ready"));
    await saveRef.current();
  }

  async function saveNow() {
    setSaving(true);
    try {
      await save();
      toast.success(i18nT("Saved"));
    } catch (cause) {
      toast.error(
        cause instanceof Error
          ? cause.message
          : i18nT("Failed to save document"),
      );
    } finally {
      setSaving(false);
    }
  }

  if (error || entitlements.error)
    return (
      <div role="alert" className="p-3 text-sm text-destructive">
        {error ?? entitlements.error?.message}
      </div>
    );
  if (!workspace || workspace.id !== workspaceId || entitlements.loading)
    return (
      <div role="status" className="p-3 text-sm text-muted-foreground">
        {i18nT("Opening document…")}
      </div>
    );

  return (
    <div className="flex h-full min-h-0 min-w-0 flex-col">
      <div
        role="toolbar"
        aria-label={i18nT("Document workspace actions")}
        className="flex h-9 shrink-0 items-center gap-1 overflow-x-auto border-b px-1.5"
      >
        <span className="mr-auto min-w-0 truncate text-xs">
          {workspace.name}
        </span>
        {!canEdit ? (
          <span className="shrink-0 text-xs text-muted-foreground">
            {i18nT("Read only")}
          </span>
        ) : null}
        {canEdit ? (
          <>
            <ShellTooltip label={i18nT("Save now")}>
              <Button
                variant="ghost"
                size="icon-sm"
                aria-label={i18nT("Save now")}
                disabled={saving}
                onClick={() => void saveNow()}
              >
                <IconDeviceFloppy className="h-3.5 w-3.5" />
              </Button>
            </ShellTooltip>
            <ActionTooltipGroup>
              <WorkspaceMaterializeButton
                entry={entry}
                projectId={workspace.project_id}
                workspaceKind="document_workspace"
                workspaceId={workspaceId}
                workspaceName={workspace.name}
                beforeMaterialize={save}
                iconOnly
              />
            </ActionTooltipGroup>
          </>
        ) : null}
        <ShellTooltip label={i18nT("Version history")}>
          <Button
            variant={historyOpen ? "secondary" : "ghost"}
            size="icon-sm"
            aria-label={i18nT("Version history")}
            aria-pressed={historyOpen}
            onClick={() => setHistoryOpen(!historyOpen)}
          >
            <IconHistory className="h-3.5 w-3.5" />
          </Button>
        </ShellTooltip>
        <CitationButton
          citingAsset={{ kind: "document_workspace", id: workspaceId }}
          triggerVariant="ghost"
          triggerSize="xs"
          iconOnly
        />
        <BundleExportButton
          asset={{ kind: "document_workspace", id: workspaceId }}
          triggerVariant="ghost"
          triggerSize="xs"
          iconOnly
        />
        <ShellTooltip label={i18nT("Info")}>
          <Button
            asChild
            variant="ghost"
            size="icon-sm"
            aria-label={i18nT("Info")}
          >
            <Link
              to={`/projects/${workspace.project_id}/document-workspaces/${workspaceId}`}
            >
              <IconInfoCircle className="h-3.5 w-3.5" />
            </Link>
          </Button>
        </ShellTooltip>
      </div>
      <div className="flex min-h-0 min-w-0 flex-1">
        <div className="min-h-0 min-w-0 flex-1">
          <CollaboraEditor
            key={`${workspaceId}-${reloadKey}`}
            {...editorProps}
            workspaceId={workspaceId}
            viewOnly={!canEdit}
            saveRef={saveRef}
          />
        </div>
        {showLocations ? (
          <DocumentWorkspaceLocationPanel workspaceId={workspaceId} />
        ) : null}
      </div>
      {historyOpen ? (
        <div className="max-h-64 shrink-0 overflow-auto border-t">
          <VersionHistorySection
            kind="document_workspace"
            assetId={workspaceId}
            allowSnapshotNow={false}
            allowRestore={canEdit}
            onRestored={() => setReloadKey((key) => key + 1)}
          />
        </div>
      ) : null}
    </div>
  );
}
