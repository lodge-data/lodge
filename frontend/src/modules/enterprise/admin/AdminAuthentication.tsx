import {
  IconAlertTriangle,
  IconFingerprint,
  IconMailForward,
  IconRefresh,
  IconShieldCheck,
  IconUsersGroup,
} from "@tabler/icons-react";
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { toast } from "sonner";
import { apiFetch } from "@/api/client";
import { Separator } from "@/components/ui/separator";
import {
  BoolRowEditable,
  IntRowEditable,
  Section,
  TextRowEditable,
} from "@/modules/enterprise/admin/AuthenticationSettingRows";
import { EditableListRow } from "@/modules/enterprise/admin/AuthenticationListRow";
import {
  OidcSetupSection,
  ProvisioningSection,
  SamlSetupSection,
} from "@/modules/enterprise/admin/AuthenticationProviderSections";
import { defineSourceText, useI18n } from "@/lib/i18n";

interface AuthConfig {
  entitlement_sso_enabled: boolean;
  entitlement_scim_enabled: boolean;
  entitlement_ldap_enabled: boolean;
  oidc_enabled: boolean;
  oidc_effective_enabled: boolean;
  oidc_provider_url: string;
  oidc_auto_create_users: boolean;
  oidc_allowed_email_domains: string[];
  oidc_allowed_google_hd: string[];
  oidc_allowed_groups: string[];
  oidc_admin_groups: string[];
  oidc_groups_claim: string;
  oidc_require_invitation: boolean;
  oidc_require_mfa: boolean;
  oidc_required_amr_values: string[];
  auth_idle_timeout_minutes: number;
  saml_enabled: boolean;
  saml_effective_enabled: boolean;
  scim_enabled: boolean;
  scim_effective_enabled: boolean;
}

interface EditableSetting {
  key: string;
  value: string | number | boolean | string[] | null;
  type: "str" | "int" | "float" | "bool" | "list";
  secret: boolean;
  is_set: boolean;
}

interface ConfigResponse {
  auth: AuthConfig;
  editable: EditableSetting[];
}

export function AdminAuthentication() {
  const { t: i18nT } = useI18n();
  const [config, setConfig] = useState<ConfigResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await apiFetch<ConfigResponse>("/admin/config");
      setConfig(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Failed to load"));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const saveSetting = async (
    key: string,
    next: string | number | boolean | string[] | null,
    label?: string,
  ) => {
    setSaving(key);
    try {
      await apiFetch("/admin/config", {
        method: "PATCH",
        body: JSON.stringify({ key, value: next }),
      });
      toast.success(i18nT("{value0} saved", { value0: label ?? key }));
      load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : i18nT("Update failed"));
    } finally {
      setSaving(null);
    }
  };

  const auth = config?.auth;
  const editableByKey = new Map(
    (config?.editable ?? []).map((setting) => [setting.key, setting]),
  );
  const editable = (key: string) => editableByKey.get(key);

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between px-2 pb-2 pt-2">
        <div className="flex items-center gap-3">
          <IconShieldCheck className="h-5 w-5 text-muted-foreground" />
          <h1 className="text-lg font-semibold text-foreground">
            {i18nT("Authentication")}
          </h1>
        </div>
        <button
          onClick={load}
          disabled={loading}
          className="flex items-center gap-1 rounded border border-border px-2 py-1 text-xs hover:bg-surface-hover disabled:opacity-50"
        >
          <IconRefresh size={12} className={loading ? "animate-spin" : ""} />
          {i18nT("Refresh")}
        </button>
      </div>
      <Separator />

      <div className="flex-1 overflow-y-auto p-4">
        <div className="mx-auto flex max-w-4xl flex-col gap-4">
          {error && (
            <div className="rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
              {error}
            </div>
          )}

          {auth && (
            <>
              <AuthAnswer auth={auth} />

              <div className="grid gap-3 md:grid-cols-3">
                <ActionCard
                  icon={<IconFingerprint size={16} />}
                  title={i18nT("Set up tenant SSO")}
                  description={defineSourceText("Connect a tenant to its own OIDC provider, verify domains, and review rollback history.")}
                  to="/admin/tenant-sso"
                  disabled={!auth.entitlement_sso_enabled}
                  disabledReason="SSO is not enabled for this deployment."
                />
                <ActionCard
                  icon={<IconMailForward size={16} />}
                  title={i18nT("Pre-approve users")}
                  description={defineSourceText("Invite users before first sign-in when invitation gating is required.")}
                  to="/admin/invitations"
                />
                <ActionCard
                  icon={<IconUsersGroup size={16} />}
                  title={i18nT("Map SCIM groups")}
                  description={defineSourceText("Connect identity-provider groups to Lodge roles and inspect provisioning drift.")}
                  to="/admin/scim-mappings"
                  disabled={!auth.entitlement_scim_enabled}
                  disabledReason="SCIM is not enabled for this deployment."
                />
              </div>

              <Section
                title={i18nT("Sign-in policy")}
                hint={defineSourceText("These controls apply immediately to new authentication checks.")}
              >
                <BoolRowEditable
                  label={defineSourceText("Auto-create users")}
                  value={auth.oidc_auto_create_users}
                  onChange={(v) =>
                    saveSetting(
                      "oidc_auto_create_users",
                      v,
                      "Auto-create users",
                    )
                  }
                  saving={saving === "oidc_auto_create_users"}
                  hint={defineSourceText("When off, OIDC users must be pre-provisioned (admin or invitation).")}
                />
                <BoolRowEditable
                  label={defineSourceText("Require invitation")}
                  value={auth.oidc_require_invitation}
                  onChange={(v) =>
                    saveSetting(
                      "oidc_require_invitation",
                      v,
                      "Require invitation",
                    )
                  }
                  saving={saving === "oidc_require_invitation"}
                  hint={defineSourceText("When on, first-time SSO users must already be invited or provisioned.")}
                />
                <BoolRowEditable
                  label={defineSourceText("Require MFA")}
                  value={auth.oidc_require_mfa}
                  onChange={(v) =>
                    saveSetting("oidc_require_mfa", v, "Require MFA")
                  }
                  saving={saving === "oidc_require_mfa"}
                  hint={defineSourceText("When on, the identity provider must prove MFA in the sign-in claims.")}
                />
                <IntRowEditable
                  label={defineSourceText("Idle timeout (minutes)")}
                  value={auth.auth_idle_timeout_minutes}
                  onSave={(v) =>
                    saveSetting("auth_idle_timeout_minutes", v, "Idle timeout")
                  }
                  saving={saving === "auth_idle_timeout_minutes"}
                  hint={defineSourceText("0 disables idle expiry.")}
                />
                <EditableListRow
                  label={defineSourceText("Accepted MFA claim values")}
                  items={auth.oidc_required_amr_values}
                  emptyLabel={defineSourceText("No accepted MFA claim values configured")}
                  onSave={(items) =>
                    saveSetting(
                      "oidc_required_amr_values",
                      items,
                      "Accepted MFA claim values",
                    )
                  }
                  saving={saving === "oidc_required_amr_values"}
                  hint={defineSourceText("Common values include mfa, otp, hwk, swk, face, and fpt.")}
                />
              </Section>

              <Section title={i18nT("Who can sign in")}>
                <EditableListRow
                  label={defineSourceText("Allowed email domains")}
                  items={auth.oidc_allowed_email_domains}
                  emptyLabel={defineSourceText("Any domain accepted by the identity provider")}
                  onSave={(items) =>
                    saveSetting(
                      "oidc_allowed_email_domains",
                      items,
                      "Allowed email domains",
                    )
                  }
                  saving={saving === "oidc_allowed_email_domains"}
                />
                <EditableListRow
                  label={defineSourceText("Google Workspace domains")}
                  items={auth.oidc_allowed_google_hd}
                  emptyLabel={defineSourceText("No Google Workspace restriction")}
                  onSave={(items) =>
                    saveSetting(
                      "oidc_allowed_google_hd",
                      items,
                      "Google Workspace domains",
                    )
                  }
                  saving={saving === "oidc_allowed_google_hd"}
                />
                <TextRowEditable
                  label={defineSourceText("Groups claim")}
                  value={auth.oidc_groups_claim}
                  onSave={(value) =>
                    saveSetting("oidc_groups_claim", value, "Groups claim")
                  }
                  saving={saving === "oidc_groups_claim"}
                />
                <EditableListRow
                  label={defineSourceText("Allowed identity-provider groups")}
                  items={auth.oidc_allowed_groups}
                  emptyLabel={defineSourceText("No group restriction")}
                  onSave={(items) =>
                    saveSetting(
                      "oidc_allowed_groups",
                      items,
                      "Allowed identity-provider groups",
                    )
                  }
                  saving={saving === "oidc_allowed_groups"}
                />
                <EditableListRow
                  label={defineSourceText("Admin groups")}
                  items={auth.oidc_admin_groups}
                  emptyLabel={defineSourceText("Admins are managed manually from Users")}
                  onSave={(items) =>
                    saveSetting("oidc_admin_groups", items, "Admin groups")
                  }
                  saving={saving === "oidc_admin_groups"}
                />
              </Section>

              <OidcSetupSection
                auth={auth}
                editable={editable}
                saveSetting={saveSetting}
                saving={saving}
              />
              <ProvisioningSection
                auth={auth}
                editable={editable}
                saveSetting={saveSetting}
                saving={saving}
              />
              <SamlSetupSection
                auth={auth}
                editable={editable}
                saveSetting={saveSetting}
                saving={saving}
              />
            </>
          )}
        </div>
      </div>
    </div>
  );
}

function AuthAnswer({ auth }: { auth: AuthConfig }) {
  const { t: i18nT } = useI18n();
  const hasSsoProvider =
    auth.oidc_effective_enabled || auth.saml_effective_enabled;
  const canProvision =
    auth.scim_effective_enabled || auth.oidc_auto_create_users;
  const blockedSso =
    (auth.oidc_enabled || auth.saml_enabled) && !auth.entitlement_sso_enabled;
  const headline = hasSsoProvider
    ? defineSourceText("SSO is available")
    : blockedSso
      ? defineSourceText("SSO is configured but not enabled")
      : defineSourceText("Password sign-in is the only ready path");
  const detail = hasSsoProvider
    ? auth.oidc_require_invitation
      ? i18nT(
          "First-time SSO users must be invited or provisioned before they can enter.",
        )
      : i18nT("Users who pass the configured provider checks can sign in.")
    : blockedSso
      ? i18nT(
          "Turn on the SSO entitlement before operators can use the configured provider.",
        )
      : i18nT(
          "Connect tenant SSO or configure a global provider before relying on enterprise sign-in.",
        );
  const border = hasSsoProvider
    ? "border-emerald-500/30 bg-emerald-500/5"
    : "border-amber-500/30 bg-amber-500/5";

  return (
    <section className={`rounded border px-4 py-3 ${border}`}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="text-xs font-semibold text-muted-foreground">
            {i18nT("Authentication answer")}
          </div>
          <h2 className="mt-1 text-lg font-semibold text-foreground">
            {headline}
          </h2>
          <p className="mt-1 max-w-3xl text-sm text-muted-foreground">
            {detail}
          </p>
        </div>
        <div className="grid min-w-64 grid-cols-2 gap-2 text-xs">
          <StatusFact label={defineSourceText("SSO")} ok={hasSsoProvider} />
          <StatusFact label={defineSourceText("MFA")} ok={auth.oidc_require_mfa} />
          <StatusFact label={defineSourceText("Invites")} ok={auth.oidc_require_invitation} />
          <StatusFact label={defineSourceText("Provisioning")} ok={canProvision} />
        </div>
      </div>
      {!hasSsoProvider && (
        <div className="mt-3 flex items-center gap-2 text-xs text-amber-700 dark:text-amber-300">
          <IconAlertTriangle size={14} />
          {i18nT("Review tenant SSO setup before onboarding enterprise users.")}
        </div>
      )}
    </section>
  );
}

function StatusFact({ label, ok }: { label: string; ok: boolean }) {
  const { t: i18nT } = useI18n();
  return (
    <div className="flex items-center justify-between rounded border border-border bg-background/60 px-2 py-1">
      <span className="text-muted-foreground">{label}</span>
      <span
        className={
          ok
            ? "font-medium text-emerald-600 dark:text-emerald-400"
            : "text-muted-foreground"
        }
      >
        {ok ? i18nT("Ready") : i18nT("Off")}
      </span>
    </div>
  );
}

function ActionCard({
  icon,
  title,
  description,
  to,
  disabled,
  disabledReason,
}: {
  icon: ReactNode;
  title: string;
  description: string;
  to: string;
  disabled?: boolean;
  disabledReason?: string;
}) {
  const body = (
    <>
      <div className="flex items-center gap-2 text-sm font-medium">
        {icon}
        {title}
      </div>
      <p className="mt-1 text-xs text-muted-foreground">{description}</p>
      {disabled && disabledReason && (
        <p className="mt-2 text-xs text-amber-700 dark:text-amber-300">
          {disabledReason}
        </p>
      )}
    </>
  );
  if (disabled) {
    return (
      <div className="rounded border border-border bg-muted/30 p-3 opacity-80">
        {body}
      </div>
    );
  }
  return (
    <Link
      to={to}
      className="rounded border border-border bg-card p-3 hover:bg-surface-hover"
    >
      {body}
    </Link>
  );
}
