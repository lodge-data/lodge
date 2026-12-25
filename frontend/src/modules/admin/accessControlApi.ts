export function accessControlRequest(
  tenantId: string | null,
  init: RequestInit = {},
): RequestInit {
  if (!tenantId) return init;
  return {
    ...init,
    headers: {
      ...Object.fromEntries(new Headers(init.headers).entries()),
      "X-Tenant-Id": tenantId,
    },
  };
}
