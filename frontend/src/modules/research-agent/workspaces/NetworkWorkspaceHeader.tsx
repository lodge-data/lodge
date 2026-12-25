import { IconNotes, IconShare } from "@tabler/icons-react";
import { CompactIconButton } from "@/components/ui/compact-icon-button";
import { BundleExportButton } from "@/modules/lineage/BundleExportButton";
import { CitationButton } from "@/modules/lineage/CitationButton";
import { ASSET_KIND_LOGOS } from "@/modules/workspace/runtimeLogos";
import { InvestigationDialog } from "./InvestigationDialog";
import type { NetworkSituation } from "./NetworkWorkspace-snapshot";
import { useNetworkWorkspacePresence } from "./useNetworkWorkspacePresence";
import { defineSourceText, useI18n } from "@/lib/i18n";

const NetworkLogo = ASSET_KIND_LOGOS.network_workspace;

interface NetworkWorkspaceHeaderProps {
  workspaceId: string;
  workspaceName: string | null;
  citationOpen: boolean;
  onCitationOpenChange: (open: boolean) => void;
  canPublish: boolean;
  showPublish: boolean;
  publishDisabledReason: string | null;
  onPublishClick: () => void;
  captureSnapshot: () => Record<string, unknown>;
  onRestoreSnapshot: (snapshot: Record<string, unknown>) => void;
  onWorkspaceRenamed: (name: string) => void;
  situation: NetworkSituation | null;
  onSituationChange: (situation: NetworkSituation | null) => void;
  investigationOpen: boolean;
  onInvestigationOpenChange: (open: boolean) => void;
  canEdit: boolean;
}

export function NetworkWorkspaceHeader({
  workspaceId,
  workspaceName,
  citationOpen,
  onCitationOpenChange,
  canPublish,
  showPublish,
  publishDisabledReason,
  onPublishClick,
  captureSnapshot,
  onRestoreSnapshot,
  onWorkspaceRenamed,
  situation,
  onSituationChange,
  investigationOpen,
  onInvestigationOpenChange,
  canEdit,
}: NetworkWorkspaceHeaderProps) {
  const { t: i18nT } = useI18n();
  const viewers = useNetworkWorkspacePresence(workspaceId);
  return (
    <>
      <NetworkLogo className="h-5 w-5 text-muted-foreground" />
      <span className="text-sm font-semibold">
        {workspaceName ?? i18nT("Network workspace")}
      </span>
      <div
        className="flex -space-x-1"
        aria-label={i18nT("{value0} active collaborators", {
          value0: viewers.length,
        })}
      >
        {viewers.slice(0, 4).map((viewer) => (
          <span
            key={viewer.user_id}
            aria-label={i18nT("{value0} is viewing", {
              value0: viewer.display_name,
            })}
            className="inline-flex size-5 items-center justify-center rounded-full border border-background bg-primary text-[9px] font-semibold uppercase text-primary-foreground"
          >
            {initials(viewer.display_name)}
          </span>
        ))}
        {viewers.length > 4 ? (
          <span className="inline-flex size-5 items-center justify-center rounded-full border border-background bg-muted text-[9px] text-muted-foreground">
            +{viewers.length - 4}
          </span>
        ) : null}
      </div>
      {canEdit ? <CompactIconButton
        variant="ghost"
        size="icon-xs"
        label={defineSourceText("Investigation")}
        tooltip={defineSourceText("Save checkpoints and discuss this investigation")}
        onClick={() => {
          onInvestigationOpenChange(true);
        }}
      >
        <IconNotes className="h-3 w-3" />
      </CompactIconButton> : null}
      <CitationButton
        citingAsset={{ kind: "network_workspace", id: workspaceId }}
        triggerVariant="ghost"
        triggerSize="xs"
        iconOnly
        open={citationOpen}
        onOpenChange={onCitationOpenChange}
      />
      <BundleExportButton
        asset={{ kind: "network_workspace", id: workspaceId }}
        triggerVariant="ghost"
        triggerSize="xs"
        iconOnly
      />
      {showPublish ? <CompactIconButton
        variant="ghost"
        size="icon-xs"
        label={defineSourceText("Publish network workspace")}
        tooltip={
          publishDisabledReason ??
          defineSourceText("Publish this workspace so it can be embedded")
        }
        onClick={onPublishClick}
        disabled={!canPublish}
      >
        <IconShare className="h-3 w-3" />
      </CompactIconButton> : null}
      {canEdit ? <InvestigationDialog
        key={`${workspaceId}:${workspaceName ?? ""}`}
        open={investigationOpen}
        onOpenChange={(next) => {
          onInvestigationOpenChange(next);
        }}
        workspaceId={workspaceId}
        workspaceName={workspaceName ?? "Network workspace"}
        captureSnapshot={captureSnapshot}
        onRestoreSnapshot={onRestoreSnapshot}
        onWorkspaceRenamed={onWorkspaceRenamed}
        situation={situation}
        onSituationChange={onSituationChange}
      /> : null}
    </>
  );
}

function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  if (!parts.length) return "?";
  return `${parts[0]![0] ?? ""}${parts.length > 1 ? (parts.at(-1)?.[0] ?? "") : ""}`.toUpperCase();
}
