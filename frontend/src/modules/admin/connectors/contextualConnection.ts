export interface ConnectionRequirement {
  connector_type: string;
  actions: string[];
  background: boolean;
  /** Why the current connection cannot be used, such as a sign-in that predates
   *  a permission the step needs. Shown before the user signs in again. */
  reason?: string | null;
}

export type RequestConnection = (
  requirement: ConnectionRequirement,
  signal: AbortSignal,
) => Promise<string | null>;

export function parseConnectionRequirement(
  value: unknown,
): ConnectionRequirement | null {
  if (!value || typeof value !== "object") return null;
  const item = value as Partial<ConnectionRequirement>;
  return typeof item.connector_type === "string" &&
    /^[a-z][a-z0-9_]*$/.test(item.connector_type) &&
    Array.isArray(item.actions) &&
    item.actions.length > 0 &&
    item.actions.every((action) => typeof action === "string") &&
    typeof item.background === "boolean"
    ? (item as ConnectionRequirement)
    : null;
}
