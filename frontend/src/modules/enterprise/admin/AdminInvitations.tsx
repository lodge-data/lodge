import {
  IconMailForward,
  IconRefresh,
  IconShieldCheck,
  IconTrash,
  IconUserPlus,
} from "@tabler/icons-react";
import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { apiFetch } from "@/api/client";
import { Separator } from "@/components/ui/separator";
import { useAdminCan } from "@/hooks/useAdminAccess";
import { useAdminTenants } from "@/hooks/useAdminTenants";
import { formatDateTime } from "@/lib/format";
import { useConfirm } from "@/providers/ConfirmProvider";
import { defineSourceText, useI18n, defineText } from "@/lib/i18n";

interface Invitation {
  id: string;
  tenant_id: string | null;
  email: string;
  is_admin_on_first_login: boolean;
  expires_at: string | null;
  /** Null for a tenant viewer when a deployment operator sent the invitation. */
  invited_by_email: string | null;
  created_at: string;
  consumed_at: string | null;
  consumed_by_user_id: string | null;
}

interface InvitationListResponse {
  invitations: Invitation[];
}

interface ConfigResponse {
  auth: { oidc_require_invitation: boolean };
}

interface TenantSsoConfig {
  require_invitation: boolean;
}

function isExpired(iso: string | null): boolean {
  if (!iso) return false;
  try {
    return new Date(iso).getTime() < Date.now();
  } catch {
    return false;
  }
}

export function AdminInvitations() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const confirm = useConfirm();
  const { systemAdmin, administrator, can } = useAdminCan();
  const { tenants, error: tenantsError } = useAdminTenants(systemAdmin);
  const tenantName = (id: string | null) =>
    id === null
      ? i18nT("Whole deployment")
      : (tenants.find((t) => t.id === id)?.name ?? id);
  const [invitations, setInvitations] = useState<Invitation[]>([]);
  const [includeConsumed, setIncludeConsumed] = useState(false);
  // null = unknown (the caller cannot read the policy); no banner is shown.
  const [requireInvitation, setRequireInvitation] = useState<boolean | null>(
    null,
  );
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // New-invitation form state
  const [newEmail, setNewEmail] = useState("");
  const [newIsAdmin, setNewIsAdmin] = useState(false);
  const [newExpires, setNewExpires] = useState("");
  const [newTenant, setNewTenant] = useState("");
  const [creating, setCreating] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const list = await apiFetch<InvitationListResponse>(
        `/admin/invitations?include_consumed=${includeConsumed}`,
      );
      setInvitations(list.invitations);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : defineSourceText("Failed to load"),
      );
    } finally {
      setLoading(false);
    }
  }, [includeConsumed]);

  useEffect(() => {
    load();
  }, [load]);

  // The require-invitation policy is fetched once on mount instead of on every
  // filter toggle. A system admin reads the deployment-wide flag; a tenant
  // admin reads their own tenant's SSO config, and only when they may.
  const canReadTenantSso = can("tenant.settings.read");
  useEffect(() => {
    const request = systemAdmin
      ? apiFetch<ConfigResponse>("/admin/config").then(
          (config) => !!config.auth?.oidc_require_invitation,
        )
      : canReadTenantSso
        ? apiFetch<TenantSsoConfig | null>("/admin/tenant/oidc-config").then(
            (config) => !!config?.require_invitation,
          )
        : null;
    if (request === null) return;
    request.then(setRequireInvitation).catch((error) => {
      console.error("Failed to load invitation policy", error);
      toast.error(i18nT("Failed to load invitation policy"));
    });
  }, [i18nT, systemAdmin, canReadTenantSso]);

  const create = async () => {
    if (!newEmail.trim() || !newEmail.includes("@")) {
      toast.error(i18nT("Enter a valid email address"));
      return;
    }
    setCreating(true);
    try {
      // Backend lowercases on insert; sending raw trimmed input keeps
      // one canonical normalization site.
      await apiFetch("/admin/invitations", {
        method: "POST",
        body: JSON.stringify({
          email: newEmail.trim(),
          is_admin_on_first_login: administrator && newIsAdmin,
          expires_at: newExpires || null,
          // Only a system admin chooses the tenant; the backend takes a
          // tenant caller's tenant from their session.
          ...(systemAdmin && newTenant ? { tenant_id: newTenant } : {}),
        }),
      });
      setNewEmail("");
      setNewIsAdmin(false);
      setNewExpires("");
      setNewTenant("");
      load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : i18nT("Create failed"));
    } finally {
      setCreating(false);
    }
  };

  const remove = async (inv: Invitation) => {
    const isHistory = inv.consumed_at !== null;
    if (
      !(await confirm({
        title: isHistory
          ? defineText("Delete consumed invitation for {value0}?", {
              value0: inv.email,
            })
          : defineText("Revoke pending invitation for {value0}?", {
              value0: inv.email,
            }),
        description: isHistory
          ? defineText(
              "Removes the audit history row. The provisioned user is not affected.",
            )
          : defineText(
              "The user can no longer sign in via OIDC unless an admin re-invites them.",
            ),
        variant: "destructive",
      }))
    )
      return;
    try {
      await apiFetch(`/admin/invitations/${inv.id}`, { method: "DELETE" });
      load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : i18nT("Delete failed"));
    }
  };

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between px-2 pb-2 pt-2">
        <div className="flex items-center gap-3">
          <IconMailForward className="h-5 w-5 text-muted-foreground" />
          <h1 className="text-lg font-semibold text-foreground">
            {i18nT("Pending invitations")}
          </h1>
        </div>
        <button
          onClick={load}
          disabled={loading}
          className="flex items-center gap-1 rounded border border-border px-2 py-1 text-xs hover:bg-surface-hover disabled:opacity-50"
        >
          <IconRefresh size={12} className={loading ? "animate-spin" : ""} />
          {i18nRich("Refresh")}
        </button>
      </div>
      <Separator />

      <div className="flex-1 overflow-y-auto p-4">
        <div className="mx-auto flex max-w-4xl flex-col gap-4">
          {requireInvitation === false && (
            <div className="rounded border border-amber-500/30 bg-amber-500/5 px-3 py-2 text-xs text-amber-700 dark:text-amber-300">
              {i18nRich(
                '<tag0>{value0}</tag0> Users who pass the configured SSO checks can still sign in without an invitation. Turn on "Require invitation" from Authentication when you want this list to become mandatory.',
                {
                  value0: i18nT("Invitation gating is off."),
                  tag0: (chunks) => <strong>{chunks}</strong>,
                },
              )}
            </div>
          )}

          {error && (
            <div className="rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
              {error}
            </div>
          )}

          <section className="rounded-lg border border-border bg-card p-4">
            <h2 className="mb-3 text-xs font-semibold text-muted-foreground">
              {i18nT("Pre-approve a new sign-in")}
            </h2>
            {tenantsError && (
              <div className="mb-3 rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
                {tenantsError}
              </div>
            )}
            <div
              className={
                systemAdmin
                  ? "grid gap-3 sm:grid-cols-[1fr_auto_auto_auto_auto]"
                  : "grid gap-3 sm:grid-cols-[1fr_auto_auto_auto]"
              }
            >
              <input
                type="email"
                value={newEmail}
                onChange={(e) => setNewEmail(e.target.value)}
                placeholder={i18nT("user@acme.com")}
                className="rounded border border-border bg-background px-2 py-1.5 text-sm outline-none focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/50"
              />
              <input
                type="datetime-local"
                value={newExpires}
                onChange={(e) => setNewExpires(e.target.value)}
                title={i18nT("Optional expiry. Empty = no expiry.")}
                className="rounded border border-border bg-background px-2 py-1.5 text-xs"
              />
              {systemAdmin && (
                <select
                  value={newTenant}
                  onChange={(e) => setNewTenant(e.target.value)}
                  title={i18nT("Tenant the invitation belongs to")}
                  className="rounded border border-border bg-background px-2 py-1.5 text-xs"
                >
                  <option value="">{i18nT("Whole deployment")}</option>
                  {tenants.map((t) => (
                    <option key={t.id} value={t.id}>
                      {t.name}
                    </option>
                  ))}
                </select>
              )}
              {administrator && (
                <label className="flex items-center gap-1.5 text-xs text-muted-foreground">
                  <input
                    type="checkbox"
                    checked={newIsAdmin}
                    onChange={(e) => setNewIsAdmin(e.target.checked)}
                  />
                  {i18nT("Admin on first login")}
                </label>
              )}
              <button
                onClick={create}
                disabled={creating}
                className="flex items-center gap-1 rounded bg-primary px-3 py-1.5 text-xs font-medium text-primary-foreground hover:opacity-90 disabled:opacity-50"
              >
                <IconUserPlus size={12} />
                {i18nT("Add")}
              </button>
            </div>
          </section>

          <section>
            <div className="mb-2 flex items-center justify-between">
              <h2 className="text-xs font-semibold text-muted-foreground">
                {i18nT("Invitations ( {value0} )", {
                  value0: invitations.length,
                })}
              </h2>
              <label className="flex items-center gap-1.5 text-caption text-muted-foreground">
                <input
                  type="checkbox"
                  checked={includeConsumed}
                  onChange={(e) => setIncludeConsumed(e.target.checked)}
                />
                {i18nT("Include consumed")}
              </label>
            </div>
            <div className="overflow-hidden rounded border border-border">
              {invitations.length === 0 ? (
                <div className="px-3 py-6 text-center text-xs text-muted-foreground">
                  {includeConsumed
                    ? i18nT("No invitations on record.")
                    : i18nT("No pending invitations.")}
                </div>
              ) : (
                <table className="w-full text-xs">
                  <thead className="bg-muted/30 text-muted-foreground">
                    <tr>
                      <th className="px-3 py-2 text-left font-medium">
                        {i18nT("Email")}
                      </th>
                      {systemAdmin && (
                        <th className="px-3 py-2 text-left font-medium">
                          {i18nT("Tenant")}
                        </th>
                      )}
                      <th className="px-3 py-2 text-left font-medium">
                        {i18nT("First-login role")}
                      </th>
                      <th className="px-3 py-2 text-left font-medium">
                        {i18nT("Expires")}
                      </th>
                      <th className="px-3 py-2 text-left font-medium">
                        {i18nT("Invited by")}
                      </th>
                      <th className="px-3 py-2 text-left font-medium">
                        {i18nT("Status")}
                      </th>
                      <th className="px-3 py-2"></th>
                    </tr>
                  </thead>
                  <tbody>
                    {invitations.map((inv) => {
                      const expired =
                        !inv.consumed_at && isExpired(inv.expires_at);
                      return (
                        <tr key={inv.id} className="border-t border-border">
                          <td className="px-3 py-2 font-medium text-foreground">
                            {inv.email}
                          </td>
                          {systemAdmin && (
                            <td className="px-3 py-2 text-muted-foreground">
                              {tenantName(inv.tenant_id)}
                            </td>
                          )}
                          <td className="px-3 py-2">
                            {inv.is_admin_on_first_login ? (
                              <span className="inline-flex items-center gap-1 rounded bg-blue-500/10 px-1.5 py-0.5 text-caption uppercase text-blue-500">
                                <IconShieldCheck size={10} />
                                {i18nRich("admin")}
                              </span>
                            ) : (
                              <span className="text-muted-foreground">
                                {i18nT("user")}
                              </span>
                            )}
                          </td>
                          <td className="px-3 py-2 text-muted-foreground">
                            {formatDateTime(inv.expires_at)}
                          </td>
                          <td className="px-3 py-2 text-muted-foreground">
                            {inv.invited_by_email ?? i18nT("Lodge support")}
                          </td>
                          <td className="px-3 py-2">
                            {inv.consumed_at ? (
                              <span className="rounded bg-green-500/10 px-1.5 py-0.5 text-caption uppercase text-green-500">
                                {i18nT("consumed")}
                              </span>
                            ) : expired ? (
                              <span className="rounded bg-muted px-1.5 py-0.5 text-caption uppercase text-muted-foreground">
                                {i18nT("expired")}
                              </span>
                            ) : (
                              <span className="rounded bg-amber-500/10 px-1.5 py-0.5 text-caption uppercase text-amber-500">
                                {i18nT("pending")}
                              </span>
                            )}
                          </td>
                          <td className="px-3 py-2 text-right">
                            <button
                              onClick={() => remove(inv)}
                              className="text-muted-foreground hover:text-destructive"
                              title={i18nT("Delete")}
                            >
                              <IconTrash size={14} />
                            </button>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              )}
            </div>
          </section>
        </div>
      </div>
    </div>
  );
}
