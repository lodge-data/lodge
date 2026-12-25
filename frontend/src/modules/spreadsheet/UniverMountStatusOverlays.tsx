import { IconLoader2 } from "@tabler/icons-react";
import { formatEditingConflict } from "./spreadsheetCollaborationFormat";
import type { SpreadsheetPresencePeer } from "./presenceOverlay";
import { useI18n } from "@/lib/i18n";

export interface UniverMountStatusOverlaysProps {
  booting: boolean;
  bootError: string | null;
  readOnly: boolean;
  editingConflictPeers: SpreadsheetPresencePeer[];
}

/**
 * Boot spinner, boot-error message, and the editing-conflict banner
 * for ``UniverMount``. Extracted verbatim from its render.
 */
export function UniverMountStatusOverlays({
  booting,
  bootError,
  readOnly,
  editingConflictPeers,
}: UniverMountStatusOverlaysProps) {
  const { rich: i18nRich } = useI18n();
  return (
    <>
      {booting && !bootError ? (
        <div className="absolute inset-0 z-10 flex items-center justify-center gap-2 bg-background/60 text-sm text-muted-foreground">
          <IconLoader2 className="h-4 w-4 animate-spin" />
          {i18nRich("Loading spreadsheet engine…")}
        </div>
      ) : null}
      {bootError ? (
        <div className="absolute inset-0 z-10 flex items-center justify-center text-sm text-destructive">
          {i18nRich("Failed to mount spreadsheet: {value0}", {
            value0: bootError,
          })}
        </div>
      ) : null}
      {!readOnly && editingConflictPeers.length > 0 ? (
        <div
          className="pointer-events-none absolute right-3 top-3 z-[9] max-w-[min(20rem,calc(100%-1.5rem))] rounded border border-amber-500/60 bg-background/95 px-2.5 py-1.5 text-xs font-medium text-amber-800 shadow-sm dark:text-amber-200"
          data-testid="spreadsheet-edit-conflict"
        >
          {formatEditingConflict(editingConflictPeers)}
        </div>
      ) : null}
    </>
  );
}

export default UniverMountStatusOverlays;
