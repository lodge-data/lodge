import type { ConnectorTypeSpec } from "@/api/types";
import type { ConnectedAccount } from "@/modules/admin/connectors/connectorSetup/types";
import { defineSourceText } from "@/lib/i18n";
import { syncWarnings } from "../syncWarningList";
import type { ProjectConnection } from "../useProjectConnections";

/** Errors a fresh sign-in can repair: the provider no longer accepts or reaches this login. */
const SIGN_IN_FIXES = new Set([
  "auth_revoked",
  "permission_drift",
  "credentials_corrupted",
  "folder_not_found",
]);
/** The warning a sync leaves for each chosen item the login could not read. */
const UNREADABLE_ITEM = "configured_item_unreadable";

/** How many chosen items this connection's last sync could not read. */
export function unreadableItems(
  connection: Pick<ProjectConnection, "last_sync_summary">,
): number {
  return syncWarnings(connection.last_sync_summary).filter(
    (warning) => warning.code === UNREADABLE_ITEM,
  ).length;
}

/** Whether this connection stopped on an error a fresh sign-in fixes. */
function stoppedBySignIn(connection: Pick<ProjectConnection, "last_error_kind">): boolean {
  return connection.last_error_kind !== null && SIGN_IN_FIXES.has(connection.last_error_kind);
}

/** Whether signing in again is the fix for this connection's problem. */
export function signInFixes(connection: ProjectConnection): boolean {
  return stoppedBySignIn(connection) || unreadableItems(connection) > 0;
}

/** One sentence on what is wrong with a login that signing in again fixes, or null. */
export function loginProblem(
  account: Pick<ConnectedAccount, "status">,
  provider: string,
  connections: ProjectConnection[],
): string | null {
  if (account.status === "revoked")
    return defineSourceText(
      "{value0} stopped accepting this login, so nothing on it syncs.",
      { value0: provider },
    );
  const stopped = connections.filter(stoppedBySignIn).length;
  if (stopped > 0)
    return stopped === 1
      ? defineSourceText("1 connection on this login stopped because {value0} refused it.", {
          value0: provider,
        })
      : defineSourceText(
          "{value0} connections on this login stopped because {value1} refused it.",
          { value0: stopped, value1: provider },
        );
  const unreadable = connections.reduce((total, item) => total + unreadableItems(item), 0);
  if (unreadable > 0)
    return unreadable === 1
      ? defineSourceText("This login can't see 1 item its connections read.")
      : defineSourceText("This login can't see {value0} items its connections read.", {
          value0: unreadable,
        });
  return null;
}

/** Whether this viewer can sign this login in again: its owner, on a provider sign-in. */
export function canSignInAgain(
  account: Pick<ConnectedAccount, "is_owner">,
  spec: Pick<ConnectorTypeSpec, "supports_oauth"> | undefined,
): boolean {
  return account.is_owner && Boolean(spec?.supports_oauth);
}
