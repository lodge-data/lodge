import type { PillTone } from "@/components/ui/pill-tones";
import { formatRelativeAge } from "@/lib/format";
import { defineSourceText } from "@/lib/i18n";
import type { ConnectedAccount } from "@/modules/admin/connectors/connectorSetup/types";
import type { ConnectionSync } from "../useConnectionSyncs";
import type { ProjectConnection } from "../useProjectConnections";
import { unreadableItems } from "./loginProblem";

export function sourceNeedsAttention(item: ProjectConnection): boolean {
  return (
    item.status === "error" ||
    item.status === "configuration_required" ||
    item.consecutive_failures > 0 ||
    item.last_error_kind != null ||
    unreadableItems(item) > 0
  );
}

export function sourceStatus(
  item: ProjectConnection,
  sync?: ConnectionSync,
): { label: string; tone: PillTone } {
  if (sync?.phase === "running") return { label: defineSourceText("Syncing"), tone: "accent" };
  if (sync?.phase === "failed") return { label: defineSourceText("Sync failed"), tone: "danger" };
  if (item.status === "disconnected")
    return { label: defineSourceText("Disconnected"), tone: "neutral" };
  if (item.status === "configuration_required")
    return { label: defineSourceText("Needs setup"), tone: "warn" };
  const unreadable = unreadableItems(item);
  if (unreadable > 0 && item.status !== "error" && item.last_error_kind == null)
    return {
      label:
        unreadable === 1
          ? defineSourceText("Can't see 1 item")
          : defineSourceText("Can't see {value0} items", { value0: unreadable }),
      tone: "warn",
    };
  if (sourceNeedsAttention(item))
    return { label: defineSourceText("Needs attention"), tone: "danger" };
  return { label: defineSourceText("Working"), tone: "good" };
}

/** A login's own problem, when it has one: revoked, or setup left unfinished. */
export function loginStatus(
  account: Pick<ConnectedAccount, "status">,
): { label: string; tone: PillTone } | undefined {
  if (account.status === "revoked")
    return { label: defineSourceText("Access revoked"), tone: "danger" };
  if (account.status === "configuring")
    return { label: defineSourceText("Finish setup"), tone: "warn" };
  return undefined;
}

export function lastSyncLabel(item: ProjectConnection): string {
  return item.last_sync_at
    ? defineSourceText("Synced {value0}", { value0: formatRelativeAge(item.last_sync_at) })
    : defineSourceText("Not synced yet");
}
