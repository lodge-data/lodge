import { IconExternalLink } from "@tabler/icons-react";
import { Link } from "react-router-dom";
import { ShellTooltip } from "@/components/layout/ShellSplitLayout";
import { Button } from "@/components/ui/button";
import { useProjectEntitlements } from "@/hooks/useProjectEntitlements";
import { AssetRenameButton } from "@/modules/asset-info/AssetRenameButton";
import { BundleExportButton } from "@/modules/lineage/BundleExportButton";
import { CitationButton } from "@/modules/lineage/CitationButton";
import type { AssetKind } from "@/modules/workspace/api";
import { AssetSharingButton } from "@/modules/members/AssetSharingButton";
import { useProjectBranch } from "@/modules/branches/ProjectBranchContext";
import { useWorkspaceEntry } from "@/modules/workspace/useManifest";
import { WorkspaceMaterializeButton } from "@/modules/workspace/WorkspaceMaterializeButton";
import type { HubKind } from "@/modules/workspace-hub/api";
import { useI18n } from "@/lib/i18n";

interface WorkspaceHubActionsProps {
  kind: HubKind;
  assetKind: AssetKind;
  workspaceId: string;
  workspaceName: string;
  projectId: string | undefined;
  openHref: string | null;
  onRenamed: (name: string) => void;
}

const AUDIENCE_MANAGED_KINDS = new Set<AssetKind>([
  "app_workspace",
  "document_workspace",
  "network_workspace",
  "spreadsheet_workspace",
  "transform",
  "workflow_automation",
  "model",
]);

export function WorkspaceHubActions({
  kind,
  assetKind,
  workspaceId,
  workspaceName,
  projectId,
  openHref,
  onRenamed,
}: WorkspaceHubActionsProps) {
  const { t: i18nT } = useI18n();
  const workspaceEntry = useWorkspaceEntry(kind);
  const { isBranch } = useProjectBranch();
  const entitlements = useProjectEntitlements(projectId);
  const canManageAudience = entitlements.has("asset.share.override");
  const canRename =
    entitlements.has("asset.write.content") ||
    (kind === "app" && entitlements.has("app.write")) ||
    (kind === "transform" && entitlements.has("transform.write"));
  return (
    <>
      {kind !== "publication" && canRename ? (
        <AssetRenameButton
          kind={assetKind}
          assetId={workspaceId}
          currentName={workspaceName}
          onRenamed={onRenamed}
          iconOnly
        />
      ) : null}
      {AUDIENCE_MANAGED_KINDS.has(assetKind) &&
      canManageAudience &&
      !isBranch &&
      projectId ? (
        <AssetSharingButton
          projectId={projectId}
          kind={assetKind}
          assetId={workspaceId}
        />
      ) : null}
      {openHref ? (
        <ShellTooltip label={i18nT("Open")}>
          <Button
            asChild
            variant="outline"
            size="icon-sm"
            aria-label={i18nT("Open")}
          >
            <Link to={openHref} aria-label={i18nT("Open")}>
              <IconExternalLink className="h-3.5 w-3.5" />
            </Link>
          </Button>
        </ShellTooltip>
      ) : null}
      <CitationButton
        citingAsset={{ kind: assetKind, id: workspaceId }}
        iconOnly
      />
      <BundleExportButton
        asset={{ kind: assetKind, id: workspaceId }}
        iconOnly
      />
      {canRename ? (
        <WorkspaceMaterializeButton
          entry={workspaceEntry}
          projectId={projectId}
          workspaceKind={kind}
          workspaceId={workspaceId}
          workspaceName={workspaceName}
        />
      ) : null}
    </>
  );
}
