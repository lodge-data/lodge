import type { LoginIdentityChanged } from "@/api/loginIdentityChanged";
import { defineSourceText } from "@/lib/i18n";
import type { ConnectedAccount } from "@/modules/admin/connectors/connectorSetup/types";
import type { ProjectConnection, ProjectConnectionsData } from "../useProjectConnections";

/**
 * A sign-in or a new key that named a different provider account than the
 * login already had. Lodge kept the current credentials and asks before it
 * switches. OAuth sign-ins arrive here through the redirect's query; a pasted
 * key arrives as the save's 409 ``login_identity_changed``.
 */
export type LoginMismatch =
  | {
      via: "sign-in";
      accountId: string;
      connectorType: string;
      /** The account the person just signed in as. */
      signedInAs: string;
      /** The account the login reads as now. */
      expected: string;
      /** The upgrade being granted when the sign-in was refused, if any. */
      retryFlag: string | null;
    }
  | {
      via: "key";
      connectorType: string;
      /** The login whose key changed, or null for a key held on the connection. */
      accountId: string | null;
      connectionId: string | null;
      signedInAs: string;
      expected: string;
      /** The new key, held server-side until the person confirms. Null when
       *  it was not held, so the switch cannot be confirmed from here. */
      pendingId: string | null;
    };

/** Query keys the OAuth callback adds when it kept the current sign-in. */
export const MISMATCH_QUERY_KEYS = [
  "login_type",
  "login_mismatch",
  "expected_login",
  "retry_flag",
] as const;

/** The refused sign-in an OAuth callback redirect describes, if any. */
export function mismatchFromQuery(params: URLSearchParams): LoginMismatch | null {
  const signedInAs = params.get("login_mismatch");
  const expected = params.get("expected_login");
  const accountId = params.get("connection_account");
  const connectorType = params.get("login_type");
  if (!signedInAs || !expected || !accountId || !connectorType) return null;
  return {
    via: "sign-in",
    accountId,
    connectorType,
    signedInAs,
    expected,
    retryFlag: params.get("retry_flag"),
  };
}

/** The switch-account screen for a key the server refused and is holding. */
export function mismatchFromChange(change: LoginIdentityChanged): LoginMismatch {
  return {
    via: "key",
    connectorType: change.connectorType,
    accountId: change.targetKind === "account" ? change.targetId : null,
    connectionId: change.targetKind === "connector" ? change.targetId : null,
    signedInAs: change.newIdentity,
    expected: change.oldIdentity,
    pendingId: change.pendingId,
  };
}

/** Where a browser goes to sign in to a login again, through Lodge's authorize step. */
export function authorizeHref(
  connectorType: string,
  query: Record<string, string>,
): string {
  return `/api/connectors/oauth/${encodeURIComponent(connectorType)}/authorize?${new URLSearchParams(query)}`;
}

/** The account a connection's login read as before someone switched it. */
export function previousLogin(
  accounts: ConnectedAccount[],
  source: Pick<ProjectConnection, "account_id" | "previous_provider_login">,
): string | undefined {
  const account = source.account_id
    ? accounts.find((item) => item.id === source.account_id)
    : undefined;
  return (
    (account ? account.previous_provider_login : source.previous_provider_login) ??
    undefined
  );
}

/** Logins that sign in as the same provider account, listed together. */
export interface LoginGroup {
  /** The provider account, or null when Lodge has not learned it yet. */
  login: string | null;
  accounts: ConnectedAccount[];
}

/** Group logins by the provider account they sign in as, keeping list order. */
export function groupByProviderAccount(accounts: ConnectedAccount[]): LoginGroup[] {
  const groups = new Map<string, LoginGroup>();
  for (const account of accounts) {
    const login = account.provider_login ?? null;
    const key = login ? `login:${login.toLowerCase()}` : `account:${account.id}`;
    const group = groups.get(key);
    if (group) group.accounts.push(account);
    else groups.set(key, { login, accounts: [account] });
  }
  return [...groups.values()];
}

/** Whether two provider accounts are known to differ. Unknown accounts never do. */
export function differentAccounts(
  a: string | null | undefined,
  b: string | null | undefined,
): boolean {
  return Boolean(a && b && a.toLowerCase() !== b.toLowerCase());
}

/** The project the current page belongs to, from its address. */
export function projectIdFromPath(pathname: string): string | null {
  const found = /^\/projects\/([^/]+)/.exec(pathname);
  return found ? decodeURIComponent(found[1]) : null;
}

/** The connections reading through the login, here and in the person's other projects. */
export function readersOf(data: ProjectConnectionsData, mismatch: LoginMismatch): string[] {
  const here = data.connections
    .filter((item) => item.account_id && item.account_id === mismatch.accountId)
    .map((item) => item.display_name);
  const account = data.accounts.find((item) => item.id === mismatch.accountId);
  const elsewhere = (account?.used_elsewhere ?? []).map((item) =>
    defineSourceText("{value0} in {value1}", {
      value0: item.name,
      value1: item.project_name,
    }),
  );
  return [...here, ...elsewhere];
}
