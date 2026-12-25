import { IconDownload, IconLoader2, IconRefresh, IconShare3, IconUpload } from "@tabler/icons-react";
import type { ReactNode } from "react";
import { CompactIconButton } from "@/components/ui/compact-icon-button";
import { BundleExportButton } from "@/modules/lineage/BundleExportButton";
import { CitationButton } from "@/modules/lineage/CitationButton";
import { formatSpreadsheetPresenceActivity, formatSpreadsheetSelection, selectionForSpreadsheetPresencePeer } from "./presenceOverlay";
import type { SpreadsheetPresencePeer } from "./useSpreadsheetPresence";
import { useI18n } from "@/lib/i18n";

interface Props {
  workspaceId: string;
  name: string;
  description: string | null;
  peers: SpreadsheetPresencePeer[];
  onJumpToPeer: (peer: SpreadsheetPresencePeer) => void;
  canPublish: boolean;
  canEdit: boolean;
  isBound: boolean;
  isServerBacked: boolean;
  reseeding: boolean;
  materializing: boolean;
  onPublish: () => void;
  onReload: () => void;
  onReseed: () => void;
  onMaterialize: () => void;
}

export function SpreadsheetWorkspaceHeader(props: Props) {
  const { t: i18nT } = useI18n();
  return (
    <header className="flex items-center justify-between gap-2 border-b px-2 py-1.5">
      <div className="flex min-w-0 flex-col">
        <span className="truncate text-sm font-semibold">{props.name}</span>
        {props.description ? <span className="truncate text-xs text-muted-foreground">{props.description}</span> : null}
      </div>
      <div className="flex shrink-0 items-center gap-1">
        <PresenceStack peers={props.peers} onJumpToPeer={props.onJumpToPeer} />
        <CitationButton citingAsset={{ kind: "spreadsheet_workspace", id: props.workspaceId }} triggerVariant="ghost" triggerSize="xs" iconOnly />
        <BundleExportButton asset={{ kind: "spreadsheet_workspace", id: props.workspaceId }} triggerVariant="ghost" triggerSize="xs" iconOnly />
        {props.canPublish ? <Action label={i18nT("Publish spreadsheet")} tooltip={props.isServerBacked ? i18nT("Large source-backed spreadsheets keep their rows in the DataTable and cannot be published as a snapshot") : i18nT("Publish this spreadsheet snapshot")} testId="spreadsheet-publish" onClick={props.onPublish} disabled={props.isServerBacked}><IconShare3 className="h-3 w-3" /></Action> : null}
        <Action label={i18nT("Reload spreadsheet")} tooltip={i18nT("Reload from server")} testId="spreadsheet-reload" onClick={props.onReload}><IconRefresh className="h-3 w-3" /></Action>
        {props.canEdit ? (
          <>
            <Action label={props.reseeding ? i18nT("Syncing from source") : i18nT("Sync from source")} tooltip={props.isBound ? i18nT("Re-pull rows from the bound DataTable, overwriting workbook edits") : i18nT("Bind to a DataTable to enable sync")} testId="spreadsheet-reseed" onClick={props.onReseed} disabled={!props.isBound || props.reseeding}><IconDownload className="h-3 w-3" /></Action>
            <Action label={props.materializing ? i18nT("Materializing to source") : i18nT("Materialize to source")} tooltip={props.isServerBacked ? i18nT("Large source-backed tables are read-only here") : props.isBound ? i18nT("Write the current workbook back to its bound DataTable") : i18nT("Bind to a DataTable to enable materialize")} testId="spreadsheet-materialize" onClick={props.onMaterialize} disabled={!props.isBound || props.isServerBacked || props.materializing} primary>{props.materializing ? <IconLoader2 className="h-3 w-3 animate-spin" /> : <IconUpload className="h-3 w-3" />}</Action>
          </>
        ) : null}
      </div>
    </header>
  );
}

function Action({ label, tooltip, testId, onClick, disabled, primary, children }: { label: string; tooltip: string; testId: string; onClick: () => void; disabled?: boolean; primary?: boolean; children: ReactNode }) {
  return <CompactIconButton variant={primary ? "default" : "ghost"} size="icon-xs" label={label} tooltip={tooltip} onClick={onClick} disabled={disabled} data-testid={testId}>{children}</CompactIconButton>;
}

function PresenceStack({ peers, onJumpToPeer }: { peers: SpreadsheetPresencePeer[]; onJumpToPeer: (peer: SpreadsheetPresencePeer) => void }) {
  const { t: i18nT } = useI18n();
  if (peers.length === 0) return null;
  const visible = [...peers].sort((left, right) => Number(selectionForSpreadsheetPresencePeer(right) !== null) - Number(selectionForSpreadsheetPresencePeer(left) !== null)).slice(0, 4);
  return (
    <div className="flex items-center gap-1" data-testid="spreadsheet-presence-stack">
      <div className="flex -space-x-1.5">
        {visible.map((peer) => {
          const title = peer.activity ? i18nT("{value0} editing {value1}", { value0: peer.name, value1: formatSpreadsheetPresenceActivity(peer.activity) }) : peer.selection ? `${peer.name} ${formatSpreadsheetSelection(peer.selection)}` : peer.name;
          return <button key={peer.clientId} type="button" aria-label={title} title={title} disabled={selectionForSpreadsheetPresencePeer(peer) === null} onClick={() => onJumpToPeer(peer)} className="inline-flex h-5 w-5 items-center justify-center rounded-full border border-background text-caption font-semibold uppercase text-white shadow-sm outline-none transition-transform hover:z-10 hover:scale-110 focus-visible:z-10 focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-default disabled:opacity-80 disabled:hover:scale-100" style={{ backgroundColor: peer.color }} data-testid="spreadsheet-presence-avatar">{initials(peer.name)}</button>;
        })}
      </div>
      {peers.length > visible.length ? <span className="text-xs text-muted-foreground">+{peers.length - visible.length}</span> : null}
    </div>
  );
}

function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  if (parts.length === 0) return "?";
  return `${parts[0]![0]}${parts.length > 1 ? parts.at(-1)![0] : ""}`.toUpperCase();
}
