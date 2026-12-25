import {
  BoolRow,
  BoolRowEditable,
  type EditableSetting,
  Row,
  SecretRowEditable,
  Section,
  TextRowEditable,
} from "@/modules/enterprise/admin/AuthenticationSettingRows";
import { EditableListRow } from "@/modules/enterprise/admin/AuthenticationListRow";
import { defineSourceText, useI18n } from "@/lib/i18n";

interface AuthConfig {
  entitlement_sso_enabled: boolean;
  entitlement_scim_enabled: boolean;
  oidc_enabled: boolean;
  oidc_effective_enabled: boolean;
  oidc_provider_url: string;
  saml_enabled: boolean;
  saml_effective_enabled: boolean;
  scim_enabled: boolean;
  scim_effective_enabled: boolean;
}

type EditableLookup = (key: string) => EditableSetting | undefined;
type SaveSetting = (
  key: string,
  next: string | number | boolean | string[] | null,
  label?: string,
) => void;

function stringList(value: EditableSetting["value"] | undefined): string[] {
  if (Array.isArray(value)) return value.map(String);
  if (typeof value === "string" && value.trim()) {
    return value
      .replace(/\n/g, ",")
      .split(",")
      .map((item) => item.trim())
      .filter(Boolean);
  }
  return [];
}

export function OidcSetupSection({
  auth,
  editable,
  saveSetting,
  saving,
}: {
  auth: AuthConfig;
  editable: EditableLookup;
  saveSetting: SaveSetting;
  saving: string | null;
}) {
  const { t: i18nT } = useI18n();
  return (
    <Section title={i18nT("OIDC setup")}>
      <BoolRowEditable
        label={defineSourceText("Enable global OIDC")}
        value={auth.oidc_enabled}
        onChange={(value) => saveSetting("oidc_enabled", value, "Global OIDC")}
        saving={saving === "oidc_enabled"}
      />
      <TextRowEditable
        label={defineSourceText("Provider URL")}
        value={auth.oidc_provider_url}
        emptyValue="Not configured"
        onSave={(value) =>
          saveSetting("oidc_provider_url", value, "Provider URL")
        }
        saving={saving === "oidc_provider_url"}
      />
      <TextRowEditable
        label={defineSourceText("Client ID")}
        value={String(editable("oidc_client_id")?.value ?? "")}
        emptyValue="Not configured"
        onSave={(value) => saveSetting("oidc_client_id", value, "Client ID")}
        saving={saving === "oidc_client_id"}
      />
      <SecretRowEditable
        label={defineSourceText("Client secret")}
        setting={editable("oidc_client_secret")}
        onSave={(value) =>
          saveSetting("oidc_client_secret", value, "Client secret")
        }
        saving={saving === "oidc_client_secret"}
      />
      <TextRowEditable
        label={defineSourceText("Redirect URI")}
        value={String(editable("oidc_redirect_uri")?.value ?? "")}
        emptyValue="Use default redirect URI"
        onSave={(value) =>
          saveSetting("oidc_redirect_uri", value, "Redirect URI")
        }
        saving={saving === "oidc_redirect_uri"}
      />
      <TextRowEditable
        label={defineSourceText("Scopes")}
        value={String(editable("oidc_scopes")?.value ?? "")}
        onSave={(value) => saveSetting("oidc_scopes", value, "Scopes")}
        saving={saving === "oidc_scopes"}
      />
      <BoolRow label={defineSourceText("SSO included")} value={auth.entitlement_sso_enabled} />
      <BoolRow
        label={defineSourceText("OIDC ready")}
        value={auth.oidc_effective_enabled}
        hint={
          auth.oidc_enabled && !auth.oidc_effective_enabled
            ? defineSourceText("OIDC is configured, but SSO is not enabled for this deployment.")
            : undefined
        }
      />
      <BoolRow
        label={defineSourceText("SAML ready")}
        value={auth.saml_effective_enabled}
        hint={
          auth.saml_enabled && !auth.saml_effective_enabled
            ? defineSourceText("SAML is configured, but SSO is not enabled for this deployment.")
            : undefined
        }
      />
      <Row
        label={defineSourceText("Effective provider")}
        value={auth.oidc_provider_url || defineSourceText("Not configured")}
      />
    </Section>
  );
}

export function ProvisioningSection({
  auth,
  editable,
  saveSetting,
  saving,
}: {
  auth: AuthConfig;
  editable: EditableLookup;
  saveSetting: SaveSetting;
  saving: string | null;
}) {
  const { t: i18nT } = useI18n();
  return (
    <Section title={i18nT("Provisioning readiness")}>
      <BoolRow label={defineSourceText("SCIM included")} value={auth.entitlement_scim_enabled} />
      <BoolRow
        label={defineSourceText("SCIM token present")}
        value={auth.scim_enabled}
        hint={
          auth.scim_enabled
            ? defineSourceText("SCIM clients can authenticate when SCIM is enabled.")
            : defineSourceText("SCIM clients cannot connect until a token is configured.")
        }
      />
      <SecretRowEditable
        label={defineSourceText("SCIM bearer token")}
        setting={editable("scim_auth_token")}
        onSave={(value) =>
          saveSetting("scim_auth_token", value, "SCIM bearer token")
        }
        saving={saving === "scim_auth_token"}
        hint={defineSourceText("Paste the same token into the identity provider's SCIM connector.")}
      />
      <BoolRow
        label={defineSourceText("SCIM ready")}
        value={auth.scim_effective_enabled}
        hint={
          auth.scim_enabled && !auth.scim_effective_enabled
            ? defineSourceText("A token is configured, but SCIM is not enabled for this deployment.")
            : undefined
        }
      />
    </Section>
  );
}

export function SamlSetupSection({
  auth,
  editable,
  saveSetting,
  saving,
}: {
  auth: AuthConfig;
  editable: EditableLookup;
  saveSetting: SaveSetting;
  saving: string | null;
}) {
  const { t: i18nT } = useI18n();
  return (
    <Section title={i18nT("SAML setup")}>
      <BoolRowEditable
        label={defineSourceText("Enable SAML")}
        value={auth.saml_enabled}
        onChange={(value) => saveSetting("saml_enabled", value, "SAML")}
        saving={saving === "saml_enabled"}
      />
      <TextRowEditable
        label={defineSourceText("Service provider entity ID")}
        value={String(editable("saml_sp_entity_id")?.value ?? "")}
        emptyValue="Not configured"
        onSave={(value) =>
          saveSetting("saml_sp_entity_id", value, "Service provider entity ID")
        }
        saving={saving === "saml_sp_entity_id"}
      />
      <TextRowEditable
        label={defineSourceText("Public app URL")}
        value={String(editable("saml_sp_base_url")?.value ?? "")}
        emptyValue="Use request host"
        onSave={(value) =>
          saveSetting("saml_sp_base_url", value, "Public app URL")
        }
        saving={saving === "saml_sp_base_url"}
      />
      <TextRowEditable
        label={defineSourceText("Identity-provider entity ID")}
        value={String(editable("saml_idp_entity_id")?.value ?? "")}
        emptyValue="Not configured"
        onSave={(value) =>
          saveSetting(
            "saml_idp_entity_id",
            value,
            "Identity-provider entity ID",
          )
        }
        saving={saving === "saml_idp_entity_id"}
      />
      <TextRowEditable
        label={defineSourceText("Identity-provider sign-in URL")}
        value={String(editable("saml_idp_sso_url")?.value ?? "")}
        emptyValue="Not configured"
        onSave={(value) =>
          saveSetting(
            "saml_idp_sso_url",
            value,
            "Identity-provider sign-in URL",
          )
        }
        saving={saving === "saml_idp_sso_url"}
      />
      <TextRowEditable
        label={defineSourceText("Identity-provider certificate")}
        value={String(editable("saml_idp_certificate")?.value ?? "")}
        emptyValue="Not configured"
        multiline
        onSave={(value) =>
          saveSetting(
            "saml_idp_certificate",
            value,
            "Identity-provider certificate",
          )
        }
        saving={saving === "saml_idp_certificate"}
      />
      <TextRowEditable
        label={defineSourceText("Service provider certificate")}
        value={String(editable("saml_sp_certificate")?.value ?? "")}
        emptyValue="Not configured"
        multiline
        onSave={(value) =>
          saveSetting(
            "saml_sp_certificate",
            value,
            "Service provider certificate",
          )
        }
        saving={saving === "saml_sp_certificate"}
      />
      <SecretRowEditable
        label={defineSourceText("Service provider private key")}
        setting={editable("saml_sp_private_key")}
        multiline
        onSave={(value) =>
          saveSetting(
            "saml_sp_private_key",
            value,
            "Service provider private key",
          )
        }
        saving={saving === "saml_sp_private_key"}
      />
      <BoolRowEditable
        label={defineSourceText("Auto-create SAML users")}
        value={Boolean(editable("saml_auto_create_users")?.value)}
        onChange={(value) =>
          saveSetting("saml_auto_create_users", value, "Auto-create SAML users")
        }
        saving={saving === "saml_auto_create_users"}
      />
      <EditableListRow
        label={defineSourceText("Allowed SAML email domains")}
        items={stringList(editable("saml_allowed_email_domains")?.value)}
        emptyLabel={defineSourceText("Any domain accepted by the identity provider")}
        onSave={(items) =>
          saveSetting(
            "saml_allowed_email_domains",
            items,
            "Allowed SAML email domains",
          )
        }
        saving={saving === "saml_allowed_email_domains"}
      />
      <TextRowEditable
        label={defineSourceText("Email attribute")}
        value={String(editable("saml_attr_email")?.value ?? "")}
        onSave={(value) =>
          saveSetting("saml_attr_email", value, "Email attribute")
        }
        saving={saving === "saml_attr_email"}
      />
      <TextRowEditable
        label={defineSourceText("Display name attribute")}
        value={String(editable("saml_attr_display_name")?.value ?? "")}
        onSave={(value) =>
          saveSetting("saml_attr_display_name", value, "Display name attribute")
        }
        saving={saving === "saml_attr_display_name"}
      />
    </Section>
  );
}
