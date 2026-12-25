import {
  IconDeviceFloppy,
  IconGitCommit,
  IconLoader2,
  IconPlayerPlay,
} from "@tabler/icons-react";
import type { ComponentType } from "react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import type { RealtimeUiState } from "@/modules/realtime/status";
import type { TransformRealtimePeer } from "../useTransformRealtimeSource";
import type { PersistAction } from "./types";
import { useI18n } from "@/lib/i18n";

export function TransformEditorToolbar({
  realtimeStatus,
  TransformKindLogo,
  transformKind,
  version,
  sourceChanged,
  archived,
  peers,
  persisting,
  running,
  editorReady,
  canRun,
  realtimeDocumentReady,
  canEdit,
  onSaveSource,
  onCheckpointSource,
  onRun,
}: {
  realtimeStatus: RealtimeUiState;
  TransformKindLogo: ComponentType<{ className?: string }>;
  transformKind: string;
  version: number;
  sourceChanged: boolean;
  archived: boolean;
  peers: TransformRealtimePeer[];
  persisting: PersistAction | null;
  running: boolean;
  editorReady: boolean;
  canRun: boolean;
  realtimeDocumentReady: boolean;
  canEdit: boolean;
  onSaveSource: () => void;
  onCheckpointSource: () => void;
  onRun: () => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  return (
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div className="text-muted-foreground flex min-w-0 flex-wrap items-center gap-2 text-xs">
        <span
          className={cn(
            "inline-flex h-2 w-2 rounded-full bg-muted",
            realtimeStatus.tone === "success" && "bg-emerald-500",
            realtimeStatus.tone === "warning" && "bg-amber-500",
            realtimeStatus.tone === "danger" && "bg-destructive",
          )}
          data-connected={realtimeStatus.connected}
          aria-hidden
        />
        <span data-testid="transform-realtime-status">
          {i18nT(realtimeStatus.label)}
        </span>
        <span className="bg-muted text-foreground inline-flex items-center gap-1 rounded px-1.5 py-0.5">
          <TransformKindLogo className="h-3 w-3" />
          {transformKind}
        </span>
        <span>{i18nRich("v {value0}", { value0: version })}</span>
        {sourceChanged && (
          <span
            className="rounded bg-amber-100 px-1.5 py-0.5 text-amber-800 dark:bg-amber-900/40 dark:text-amber-300"
            data-testid="transform-source-dirty"
          >
            {i18nT("unsaved")}
          </span>
        )}
        {archived && (
          <span className="rounded bg-amber-100 px-1.5 py-0.5 text-amber-800 dark:bg-amber-900/40 dark:text-amber-300">
            {i18nT("archived")}
          </span>
        )}
        {peers.length > 0 && <PeerPresence peers={peers} />}
      </div>
      {canEdit ? <div className="flex flex-wrap items-center gap-2">
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={onSaveSource}
          disabled={!editorReady || !sourceChanged}
          data-testid="save-transform-source-btn"
        >
          {persisting === "save" ? (
            <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <IconDeviceFloppy className="h-3.5 w-3.5" />
          )}{" "}
          {i18nRich("Save")}
        </Button>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={onCheckpointSource}
          disabled={!editorReady || !realtimeDocumentReady}
          data-testid="checkpoint-transform-source-btn"
        >
          {persisting === "checkpoint" ? (
            <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <IconGitCommit className="h-3.5 w-3.5" />
          )}{" "}
          {i18nRich("Checkpoint")}
        </Button>
        <Button
          type="button"
          size="sm"
          onClick={onRun}
          disabled={!canRun}
          data-testid="run-transform-btn"
        >
          {persisting === "run" || running ? (
            <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <IconPlayerPlay className="h-3.5 w-3.5" />
          )}{" "}
          {i18nRich("Run")}
        </Button>
      </div> : null}
    </div>
  );
}

function PeerPresence({ peers }: { peers: TransformRealtimePeer[] }) {
  return (
    <span
      className="flex min-w-0 items-center gap-1"
      data-testid="transform-realtime-presence"
    >
      {peers.slice(0, 3).map((peer) => (
        <span
          key={peer.clientId}
          className="bg-muted text-foreground rounded px-1.5 py-0.5"
        >
          {peer.name}
          {peer.cursor && (
            <span className="text-muted-foreground">
              {" "}
              {formatPeerCursor(peer.cursor)}
            </span>
          )}
        </span>
      ))}
      {peers.length > 3 && <span>+{peers.length - 3}</span>}
    </span>
  );
}

function formatPeerCursor(cursor: { anchor: number; head: number }) {
  if (cursor.anchor === cursor.head) return `@${cursor.head}`;
  return `@${Math.min(cursor.anchor, cursor.head)}-${Math.max(
    cursor.anchor,
    cursor.head,
  )}`;
}
