import { apiFetch } from "@/api/client";
import { OPERATOR_SCOPES } from "@/modules/admin/apiKeyScopePresets";

interface IssuedKey {
  plaintext: string;
}

const KEY_LIFETIME_DAYS = 30;
const KEY_RATE_LIMIT_PER_MINUTE = 600;

/** Issue a project-scoped key with the Agent operator preset. Scopes the
 * server does not offer are left out, so the key is never wider than the
 * catalog the caller can see. The plaintext is returned once. */
export async function issueAgentKey(
  projectId: string,
  projectName: string,
): Promise<string> {
  const catalog = await apiFetch<{ name: string }[]>("/api-keys/scopes");
  const offered = new Set(catalog.map((scope) => scope.name));
  const issued = await apiFetch<IssuedKey>("/api-keys", {
    method: "POST",
    body: JSON.stringify({
      name: `Setup agent: ${projectName}`.slice(0, 120),
      scopes: OPERATOR_SCOPES.filter((scope) => offered.has(scope)),
      project_ids: [projectId],
      expires_in_days: KEY_LIFETIME_DAYS,
      rate_limit_per_minute: KEY_RATE_LIMIT_PER_MINUTE,
    }),
  });
  return issued.plaintext;
}
