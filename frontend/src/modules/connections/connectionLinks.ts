/** The search parameter that opens one connection on a project's Connections page. */
export const CONNECTION_PARAM = "connection";
export const CONNECTION_ACCOUNT_PARAM = "connection_account";
/** The write action a link asks the login's owner to allow, ticked ready to save. */
export const CONNECTION_ALLOW_PARAM = "allow";

/** A link to a project's Connections page. */
export function connectionsHref(projectId: string): string {
  return `/projects/${encodeURIComponent(projectId)}/connections`;
}

/** A link to one connected login's page in a project's Connections. With
 * `allow`, the page opens with that write action ticked for the owner to save. */
export function connectionAccountHref(
  projectId: string,
  accountId: string,
  allow?: string,
): string {
  const params = new URLSearchParams({ [CONNECTION_ACCOUNT_PARAM]: accountId });
  if (allow) params.set(CONNECTION_ALLOW_PARAM, allow);
  return `${connectionsHref(projectId)}?${params.toString()}`;
}

/** A link to one connection's page in its project. */
export function connectionHref(
  projectId: string,
  connectionId: string,
): string {
  const params = new URLSearchParams({ [CONNECTION_PARAM]: connectionId });
  return `${connectionsHref(projectId)}?${params.toString()}`;
}
