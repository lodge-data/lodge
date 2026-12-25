import {
  IconKey,
  IconLoader2,
  IconShieldCheck,
  IconTrash,
} from "@tabler/icons-react";
import { useCallback, useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { toast } from "sonner";
import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Separator } from "@/components/ui/separator";
import { useAdminAccess } from "@/hooks/useAdminAccess";
import { useAdminTenantTarget } from "@/hooks/useAdminTenantTarget";
import { useConfirm } from "@/providers/ConfirmProvider";
import { defineSourceText, useI18n, getActiveLocale } from "@/lib/i18n";

interface OidcConfig {
  id: string;
  tenant_id: string;
  provider_url: string;
  client_id: string;
  has_client_secret: boolean;
  scopes: string;
  provider_name: string;
  enabled: boolean;
  allowed_email_domains: string;
  auto_create_users: boolean;
  require_invitation: boolean;
  require_verified_domain: boolean;
  created_at: string;
  updated_at: string;
}

interface OidcForm {
  provider_url: string;
  client_id: string;
  client_secret: string;
  scopes: string;
  provider_name: string;
  enabled: boolean;
  allowed_email_domains: string;
  auto_create_users: boolean;
  require_invitation: boolean;
  require_verified_domain: boolean;
}

interface DomainVerification {
  id: string;
  domain: string;
  status: "pending" | "verified" | "failed";
  challenge_record_name: string;
  challenge_record_value: string;
  last_error: string | null;
  verified_at: string | null;
  last_checked_at: string | null;
}

interface ConfigRevision {
  id: string;
  config_id: string;
  verb: "upsert" | "patch" | "delete" | "rollback";
  actor_id: string | null;
  created_at: string;
  provider_url: string | null;
  client_id: string | null;
  has_client_secret: boolean;
  scopes: string | null;
  provider_name: string | null;
  enabled: boolean | null;
  allowed_email_domains: string | null;
  auto_create_users: boolean | null;
  require_invitation: boolean | null;
  require_verified_domain: boolean | null;
}

const EMPTY_FORM: OidcForm = {
  provider_url: "",
  client_id: "",
  client_secret: "",
  scopes: "openid email profile",
  provider_name: "SSO",
  enabled: true,
  allowed_email_domains: "",
  auto_create_users: true,
  require_invitation: false,
  require_verified_domain: false,
};

function formFromConfig(c: OidcConfig): OidcForm {
  return {
    provider_url: c.provider_url,
    client_id: c.client_id,
    client_secret: "",
    scopes: c.scopes,
    provider_name: c.provider_name,
    enabled: c.enabled,
    allowed_email_domains: c.allowed_email_domains,
    auto_create_users: c.auto_create_users,
    require_invitation: c.require_invitation,
    require_verified_domain: c.require_verified_domain,
  };
}

function ToggleRow({
  label,
  hint,
  checked,
  onChange,
}: {
  label: string;
  hint: string;
  checked: boolean;
  onChange: (v: boolean) => void;
}) {
  return (
    <label className="flex cursor-pointer items-center justify-between rounded-lg border border-border px-4 py-3">
      <div>
        <div className="text-sm font-medium">{label}</div>
        <div className="text-xs text-muted-foreground">{hint}</div>
      </div>
      <input
        type="checkbox"
        className="h-4 w-4 rounded border-border"
        checked={checked}
        onChange={(e) => onChange(e.target.checked)}
      />
    </label>
  );
}

export function AdminTenantOidc() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const confirm = useConfirm();
  const [searchParams] = useSearchParams();
  const requestedTenantId = searchParams.get("tenant_id");
  const {
    tenants,
    tenantId,
    setTenantId,
    error: tenantsError,
  } = useAdminTenantTarget(requestedTenantId);
  const { access } = useAdminAccess();
  const ssoEntitled = access.entitlements.sso;
  // Reading takes tenant.settings.read (the route rule). Changing a tenant's
  // identity provider decides who can sign in as whom, so it is
  // administrator-only on top of tenant.settings.write.
  const canWrite =
    access.systemAdmin ||
    (access.administrator && access.capabilities.has("tenant.settings.write"));
  const [config, setConfig] = useState<OidcConfig | null>(null);
  const [form, setForm] = useState<OidcForm>(EMPTY_FORM);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [verifications, setVerifications] = useState<DomainVerification[]>([]);
  const [verifyingDomain, setVerifyingDomain] = useState<string | null>(null);
  const [history, setHistory] = useState<ConfigRevision[]>([]);
  const [rollbackingId, setRollbackingId] = useState<string | null>(null);

  const refreshVerifications = useCallback(async () => {
    if (!tenantId || ssoEntitled === false) {
      setVerifications([]);
      return;
    }
    try {
      const rows = await apiFetch<DomainVerification[]>(
        "/admin/tenant/oidc-config/domains",
        { headers: { "X-Tenant-Id": tenantId } },
      );
      setVerifications(rows ?? []);
    } catch {
      // A 404/empty here is non-fatal — the verification endpoint
      // returns [] when no config exists yet.
      setVerifications([]);
    }
  }, [tenantId, ssoEntitled]);

  const refreshHistory = useCallback(async () => {
    if (!tenantId) {
      setHistory([]);
      return;
    }
    try {
      const rows = await apiFetch<ConfigRevision[]>(
        "/admin/tenant/oidc-config/history?limit=20",
        { headers: { "X-Tenant-Id": tenantId } },
      );
      setHistory(rows ?? []);
    } catch {
      setHistory([]);
    }
  }, [tenantId]);

  const load = useCallback(async () => {
    if (!tenantId) return;
    setLoading(true);
    setError(null);
    try {
      const data = await apiFetch<OidcConfig | null>(
        "/admin/tenant/oidc-config",
        {
          headers: { "X-Tenant-Id": tenantId },
        },
      );
      setConfig(data);
      setForm(data ? formFromConfig(data) : EMPTY_FORM);
      await refreshVerifications();
      await refreshHistory();
    } catch (e: unknown) {
      setError(
        e instanceof Error
          ? e.message
          : defineSourceText("Failed to load OIDC config"),
      );
    } finally {
      setLoading(false);
    }
  }, [tenantId, refreshVerifications, refreshHistory]);

  async function handleVerifyDomain(domain: string) {
    if (!tenantId) return;
    if (ssoEntitled === false) {
      toast.error(i18nT("SSO add-on is not enabled for this deployment."));
      return;
    }
    setVerifyingDomain(domain);
    try {
      const updated = await apiFetch<DomainVerification>(
        `/admin/tenant/oidc-config/domains/${encodeURIComponent(domain)}/verify`,
        { method: "POST", headers: { "X-Tenant-Id": tenantId } },
      );
      setVerifications((prev) =>
        prev.map((v) => (v.domain === domain ? updated : v)),
      );
      if (updated.status === "verified") {
        toast.success(i18nT("Verified {value0}", { value0: domain }));
      } else {
        toast.error(
          i18nT("{value0}: {value1}", {
            value0: domain,
            value1: updated.last_error ?? i18nT("verification failed"),
          }),
        );
      }
    } catch (e: unknown) {
      toast.error(e instanceof Error ? e.message : i18nT("Verify failed"));
    } finally {
      setVerifyingDomain(null);
    }
  }

  async function handleRotateChallenge(domain: string) {
    if (!tenantId) return;
    if (ssoEntitled === false) {
      toast.error(i18nT("SSO add-on is not enabled for this deployment."));
      return;
    }
    setVerifyingDomain(domain);
    try {
      const updated = await apiFetch<DomainVerification>(
        `/admin/tenant/oidc-config/domains/${encodeURIComponent(domain)}/challenge`,
        {
          method: "POST",
          headers: { "X-Tenant-Id": tenantId },
          body: JSON.stringify({ rotate_token: true }),
        },
      );
      setVerifications((prev) =>
        prev.map((v) => (v.domain === domain ? updated : v)),
      );
      toast.success(
        i18nT("Rotated challenge for {value0}", { value0: domain }),
      );
    } catch (e: unknown) {
      toast.error(e instanceof Error ? e.message : i18nT("Rotate failed"));
    } finally {
      setVerifyingDomain(null);
    }
  }

  async function handleRollback(revisionId: string) {
    if (!tenantId) return;
    if (ssoEntitled === false) {
      toast.error(i18nT("SSO add-on is not enabled for this deployment."));
      return;
    }
    const confirmed = await confirm({
      title: i18nT("Roll back OIDC config?"),
      description: i18nT(
        "Restores the saved sign-in setup from this point in history. The rollback is also recorded, so operators can audit who changed it.",
      ),
      confirmLabel: i18nT("Roll back"),
    });
    if (!confirmed) return;
    setRollbackingId(revisionId);
    try {
      const restored = await apiFetch<OidcConfig | null>(
        `/admin/tenant/oidc-config/rollback/${revisionId}`,
        { method: "POST", headers: { "X-Tenant-Id": tenantId } },
      );
      if (restored) {
        setConfig(restored);
        setForm(formFromConfig(restored));
        toast.success(i18nT("Config restored from revision"));
      } else {
        setConfig(null);
        setForm(EMPTY_FORM);
        toast.success(i18nT("Rolled back to empty pre-state — config removed"));
      }
      await refreshVerifications();
      await refreshHistory();
    } catch (e: unknown) {
      toast.error(e instanceof Error ? e.message : i18nT("Rollback failed"));
    } finally {
      setRollbackingId(null);
    }
  }

  useEffect(() => {
    if (tenantId) load();
  }, [tenantId, load]);

  function set<K extends keyof OidcForm>(key: K, value: OidcForm[K]) {
    setForm((f) => ({ ...f, [key]: value }));
  }

  async function handleSave() {
    if (!tenantId) return;
    if (ssoEntitled === false) {
      toast.error(i18nT("SSO add-on is not enabled for this deployment."));
      return;
    }
    if (!form.provider_url.trim() || !form.client_id.trim()) {
      toast.error(i18nT("Provider URL and Client ID are required."));
      return;
    }
    if (!config && !form.client_secret.trim()) {
      toast.error(
        i18nT("Client Secret is required when creating a new config."),
      );
      return;
    }
    setSaving(true);
    try {
      const body: Record<string, unknown> = {
        provider_url: form.provider_url.trim(),
        client_id: form.client_id.trim(),
        scopes: form.scopes.trim() || "openid email profile",
        provider_name: form.provider_name.trim() || "SSO",
        enabled: form.enabled,
        allowed_email_domains: form.allowed_email_domains.trim(),
        auto_create_users: form.auto_create_users,
        require_invitation: form.require_invitation,
        require_verified_domain: form.require_verified_domain,
      };
      if (form.client_secret.trim()) {
        body.client_secret = form.client_secret.trim();
      }

      const method = config ? "PATCH" : "PUT";

      const updated = await apiFetch<OidcConfig>("/admin/tenant/oidc-config", {
        method,
        headers: { "X-Tenant-Id": tenantId },
        body: JSON.stringify(body),
      });
      setConfig(updated);
      setForm(formFromConfig(updated));
      await refreshVerifications();
      await refreshHistory();
      toast.success(i18nT("Tenant SSO saved"));
    } catch (e: unknown) {
      toast.error(e instanceof Error ? e.message : i18nT("Failed to save"));
    } finally {
      setSaving(false);
    }
  }

  async function handleDelete() {
    if (!tenantId || !config) return;
    const confirmed = await confirm({
      title: i18nT("Remove OIDC config?"),
      description: i18nT(
        "This tenant will stop using its own SSO provider and fall back to the default sign-in setup.",
      ),
      confirmLabel: i18nT("Remove config"),
      variant: "destructive",
    });
    if (!confirmed) return;
    setDeleting(true);
    try {
      await apiFetch("/admin/tenant/oidc-config", {
        method: "DELETE",
        headers: { "X-Tenant-Id": tenantId },
      });
      setConfig(null);
      setForm(EMPTY_FORM);
      await refreshVerifications();
      await refreshHistory();
      toast.success(i18nT("Tenant SSO removed"));
    } catch (e: unknown) {
      toast.error(e instanceof Error ? e.message : i18nT("Failed to delete"));
    } finally {
      setDeleting(false);
    }
  }

  if (!tenantId && !error && !tenantsError) {
    return (
      <div className="p-6 text-sm text-muted-foreground">
        {i18nT("No tenants found. Create a tenant first via the Tenants page.")}
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-3xl space-y-6 p-6">
      <div className="flex items-center justify-between">
        <div>
          <div className="flex items-center gap-2 text-lg font-semibold">
            <IconShieldCheck className="h-5 w-5" />
            {i18nT("Tenant SSO")}
          </div>
          <p className="mt-1 text-sm text-muted-foreground">
            {i18nT(
              "Connect a tenant to its own identity provider. Users signing in through that tenant&apos;s domain use this setup.",
            )}
          </p>
        </div>
        {tenants.length > 1 && (
          <select
            className="rounded border border-border bg-background px-2 py-1.5 text-sm"
            value={tenantId}
            onChange={(e) => setTenantId(e.target.value)}
          >
            {tenants.map((t) => (
              <option key={t.id} value={t.id}>
                {t.name}
              </option>
            ))}
          </select>
        )}
      </div>

      {(error ?? tenantsError) && (
        <div className="rounded-lg bg-destructive/10 px-4 py-3 text-sm text-destructive">
          {error ?? tenantsError}
        </div>
      )}

      {loading && (
        <div className="flex items-center gap-2 text-sm text-muted-foreground">
          <IconLoader2 className="h-4 w-4 animate-spin" />
          {i18nRich("Loading…")}
        </div>
      )}

      {!loading && !canWrite && (
        <div className="rounded-lg border border-border bg-muted px-4 py-3 text-sm text-muted-foreground">
          {i18nT(
            "You can view this tenant's SSO setup. Only an administrator can change it.",
          )}
        </div>
      )}

      {!loading && (
        <fieldset disabled={!canWrite} className="contents">
          {ssoEntitled === false && (
            <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-4 py-3 text-sm text-amber-700 dark:text-amber-400">
              {i18nT("SSO add-on is not enabled for this deployment.")}
            </div>
          )}

          <div
            className={`rounded-lg border px-4 py-3 text-sm ${
              config
                ? config.enabled
                  ? "border-green-500/30 bg-green-500/10 text-green-700 dark:text-green-400"
                  : "border-yellow-500/30 bg-yellow-500/10 text-yellow-700 dark:text-yellow-400"
                : "border-border bg-muted text-muted-foreground"
            }`}
          >
            {config
              ? config.enabled
                ? i18nT(
                    'Tenant SSO is active. Users see "Sign in with {value0}" on this tenant\'s login page.',
                    { value0: config.provider_name },
                  )
                : i18nT(
                    "Tenant SSO is saved but turned off. Users fall back to the default sign-in setup.",
                  )
              : i18nT(
                  "No tenant-specific SSO is configured. Users fall back to the default sign-in setup.",
                )}
          </div>

          <Separator />

          <div className="space-y-5">
            <h3 className="text-sm font-semibold">
              {i18nT("Identity provider")}
            </h3>

            <div className="space-y-1.5">
              <div className="text-sm font-medium">{i18nT("Provider URL")}</div>
              <Input
                placeholder="https://accounts.google.com"
                value={form.provider_url}
                onChange={(e) => set("provider_url", e.target.value)}
              />
              <p className="text-xs text-muted-foreground">
                {i18nRich(
                  "Base URL for the identity provider. Lodge discovers the provider metadata from <tag0> {value0} </tag0>",
                  {
                    value0: "/.well-known/openid-configuration",
                    tag0: (chunks) => (
                      <code className="rounded bg-muted px-1">{chunks}</code>
                    ),
                  },
                )}
              </p>
            </div>

            <div className="grid grid-cols-2 gap-4">
              <div className="space-y-1.5">
                <div className="text-sm font-medium">{i18nT("Client ID")}</div>
                <Input
                  value={form.client_id}
                  onChange={(e) => set("client_id", e.target.value)}
                />
              </div>
              <div className="space-y-1.5">
                <div className="text-sm font-medium">
                  {i18nT("Client Secret {value0}", { value0: " " })}{" "}
                  {config?.has_client_secret && (
                    <span className="ml-2 text-xs font-normal text-muted-foreground">
                      {i18nT("(leave blank to keep current)")}
                    </span>
                  )}
                </div>
                <div className="relative">
                  <IconKey className="absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" />
                  <Input
                    type="password"
                    className="pl-8"
                    placeholder={
                      config?.has_client_secret
                        ? "••••••••"
                        : i18nT("Paste client secret")
                    }
                    value={form.client_secret}
                    onChange={(e) => set("client_secret", e.target.value)}
                    autoComplete="new-password"
                  />
                </div>
              </div>
            </div>

            <div className="grid grid-cols-2 gap-4">
              <div className="space-y-1.5">
                <div className="text-sm font-medium">
                  {i18nT("Sign-in button label")}
                </div>
                <Input
                  placeholder={i18nT("SSO")}
                  value={form.provider_name}
                  onChange={(e) => set("provider_name", e.target.value)}
                />
                <p className="text-xs text-muted-foreground">
                  {i18nT(
                    'Login button shows: "Sign in with {value0} {value1} "',
                    { value0: " ", value1: form.provider_name || i18nT("SSO") },
                  )}
                </p>
              </div>
              <div className="space-y-1.5">
                <div className="text-sm font-medium">{i18nT("Scopes")}</div>
                <Input
                  placeholder={i18nT("openid email profile")}
                  value={form.scopes}
                  onChange={(e) => set("scopes", e.target.value)}
                />
              </div>
            </div>

            <Separator />
            <h3 className="text-sm font-semibold">{i18nT("Access control")}</h3>

            <div className="space-y-1.5">
              <div className="text-sm font-medium">
                {i18nT("Allowed email domains")}
              </div>
              <Input
                placeholder={i18nT(
                  "acme.com, acme.org (leave blank to allow any)",
                )}
                value={form.allowed_email_domains}
                onChange={(e) => set("allowed_email_domains", e.target.value)}
              />
              <p className="text-xs text-muted-foreground">
                {i18nT(
                  "Comma-separated. Only matching domains can sign in through this provider.",
                )}
              </p>
            </div>

            <div className="space-y-3">
              <ToggleRow
                label={defineSourceText("Auto-create users")}
                hint={defineSourceText(
                  "Provision a new account on first sign-in if no match exists",
                )}
                checked={form.auto_create_users}
                onChange={(v) => set("auto_create_users", v)}
              />
              <ToggleRow
                label={defineSourceText("Require invitation")}
                hint={defineSourceText(
                  "Only pre-approved users can sign in for the first time",
                )}
                checked={form.require_invitation}
                onChange={(v) => set("require_invitation", v)}
              />
              <ToggleRow
                label={defineSourceText("Require verified domain")}
                hint={defineSourceText(
                  "When on, only DNS-verified email domains in the allowlist permit sign-in. Verify domains below before enabling — turning this on with no verified rows blocks every sign-in.",
                )}
                checked={form.require_verified_domain}
                onChange={(v) => set("require_verified_domain", v)}
              />
              <ToggleRow
                label={defineSourceText("Enabled")}
                hint={defineSourceText(
                  "When off, this tenant uses the default sign-in setup.",
                )}
                checked={form.enabled}
                onChange={(v) => set("enabled", v)}
              />
            </div>
          </div>

          <Separator />

          <div className="flex items-center justify-between">
            <div>
              {config && (
                <Button
                  variant="ghost"
                  size="sm"
                  className="text-destructive hover:text-destructive"
                  onClick={handleDelete}
                  disabled={deleting}
                >
                  {deleting ? (
                    <IconLoader2 className="mr-1.5 h-4 w-4 animate-spin" />
                  ) : (
                    <IconTrash className="mr-1.5 h-4 w-4" />
                  )}{" "}
                  {i18nRich("Remove config")}
                </Button>
              )}
            </div>
            <Button
              onClick={handleSave}
              disabled={saving || loading || ssoEntitled === false}
            >
              {saving && (
                <IconLoader2 className="mr-1.5 h-4 w-4 animate-spin" />
              )}
              {config ? i18nT("Save changes") : i18nT("Create config")}
            </Button>
          </div>

          {config && (
            <p className="text-xs text-muted-foreground">
              {i18nRich("Last updated: {value0}", {
                value0: new Date(config.updated_at).toLocaleString(
                  getActiveLocale(),
                ),
              })}
            </p>
          )}

          {config && verifications.length > 0 && (
            <>
              <Separator />
              <div className="space-y-3">
                <div>
                  <h3 className="text-sm font-semibold">
                    {i18nT("Domain verification")}
                  </h3>
                  <p className="mt-1 text-xs text-muted-foreground">
                    {i18nT(
                      "Publish each TXT record at the named host, then click Verify. Once green, flip on &ldquo;Require verified domain&rdquo; above.",
                    )}
                  </p>
                </div>
                <div className="space-y-3">
                  {verifications.map((v) => (
                    <div
                      key={v.id}
                      className="rounded-lg border border-border p-4"
                    >
                      <div className="flex items-start justify-between gap-3">
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-2">
                            <code className="text-sm font-medium">
                              {v.domain}
                            </code>
                            <span
                              className={`rounded-full px-2 py-0.5 text-xs ${
                                v.status === "verified"
                                  ? "bg-green-500/10 text-green-700 dark:text-green-400"
                                  : v.status === "failed"
                                    ? "bg-destructive/10 text-destructive"
                                    : "bg-muted text-muted-foreground"
                              }`}
                            >
                              {v.status}
                            </span>
                          </div>
                          <div className="mt-2 space-y-1 text-xs text-muted-foreground">
                            <div>
                              <span className="font-medium">
                                {i18nT("Record name:")}
                              </span>{" "}
                              <code className="rounded bg-muted px-1">
                                {v.challenge_record_name}
                              </code>
                            </div>
                            <div>
                              <span className="font-medium">
                                {i18nT("Record value:")}
                              </span>{" "}
                              <code className="rounded bg-muted px-1 break-all">
                                {v.challenge_record_value}
                              </code>
                            </div>
                            {v.last_error && (
                              <div className="text-destructive">
                                {i18nRich("Last error: {value0}", {
                                  value0: v.last_error,
                                })}
                              </div>
                            )}
                            {v.verified_at && (
                              <div>
                                {i18nRich("Verified: {value0}", {
                                  value0: new Date(
                                    v.verified_at,
                                  ).toLocaleString(getActiveLocale()),
                                })}
                              </div>
                            )}
                          </div>
                        </div>
                        <div className="flex shrink-0 flex-col gap-1.5">
                          <Button
                            size="sm"
                            onClick={() => handleVerifyDomain(v.domain)}
                            disabled={
                              verifyingDomain === v.domain ||
                              ssoEntitled === false
                            }
                          >
                            {verifyingDomain === v.domain ? (
                              <IconLoader2 className="mr-1.5 h-4 w-4 animate-spin" />
                            ) : null}{" "}
                            {i18nT("{value0} Verify", { value0: " " })}
                          </Button>
                          <Button
                            size="sm"
                            variant="ghost"
                            onClick={() => handleRotateChallenge(v.domain)}
                            disabled={
                              verifyingDomain === v.domain ||
                              ssoEntitled === false
                            }
                          >
                            {i18nT("Rotate token")}
                          </Button>
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            </>
          )}

          {history.length > 0 && (
            <>
              <Separator />
              <div className="space-y-3">
                <div>
                  <h3 className="text-sm font-semibold">
                    {i18nT("Revision history")}
                  </h3>
                  <p className="mt-1 text-xs text-muted-foreground">
                    {i18nRich(
                      "Most recent {value0} mutations. Roll back to a snapshot to restore that prior state. Plaintext secrets are never recorded; only ciphertext presence is preserved.",
                      { value0: history.length },
                    )}
                  </p>
                </div>
                <div className="space-y-2">
                  {history.map((rev) => (
                    <div
                      key={rev.id}
                      className="flex items-center justify-between rounded-lg border border-border px-4 py-3 text-sm"
                    >
                      <div className="min-w-0">
                        <div className="font-medium">
                          {rev.verb}
                          {rev.has_client_secret && (
                            <span className="ml-2 text-xs font-normal text-muted-foreground">
                              {i18nT("(had secret)")}
                            </span>
                          )}
                        </div>
                        <div className="text-xs text-muted-foreground">
                          {new Date(rev.created_at).toLocaleString(
                            getActiveLocale(),
                          )}
                        </div>
                      </div>
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => handleRollback(rev.id)}
                        disabled={
                          rollbackingId === rev.id || ssoEntitled === false
                        }
                      >
                        {rollbackingId === rev.id ? (
                          <IconLoader2 className="mr-1.5 h-4 w-4 animate-spin" />
                        ) : null}{" "}
                        {i18nT("{value0} Roll back to this", { value0: " " })}
                      </Button>
                    </div>
                  ))}
                </div>
              </div>
            </>
          )}
        </fieldset>
      )}
    </div>
  );
}
