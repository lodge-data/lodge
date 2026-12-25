/** API paths for the metering views (usage, quotas, billing, attribution).
 *
 * A system admin reads any tenant through the `{tenant_id}` / `?tenant_id=`
 * routes. Everyone else reads their own tenant through the `/self` routes,
 * which take no tenant parameter at all: the backend resolves the tenant from
 * the caller, so there is nothing to point at another tenant.
 */

/** `/admin/<resource>/{tenant_id}` for operators, `/admin/<resource>/self` otherwise. */
export function tenantPathSegment(
  base: string,
  systemAdmin: boolean,
  tenantId: string,
): string {
  return systemAdmin ? `${base}/${tenantId}` : `${base}/self`;
}

/** `/admin/<resource>?tenant_id=` for operators, `/admin/<resource>/self` otherwise. */
export function tenantQueryPath(
  base: string,
  systemAdmin: boolean,
  tenantId: string,
  params?: URLSearchParams,
): string {
  if (!systemAdmin) {
    const query = params?.toString();
    return query ? `${base}/self?${query}` : `${base}/self`;
  }
  const withTenant = new URLSearchParams(params);
  withTenant.set("tenant_id", tenantId);
  return `${base}?${withTenant.toString()}`;
}
