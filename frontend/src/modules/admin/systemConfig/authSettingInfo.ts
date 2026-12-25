import type { SettingInfo } from "./types";
import { defineText } from "@/lib/i18n";

export const AUTH_KEY_INFO: Record<string, SettingInfo> = {
  oidc_enabled: {
    label: defineText("Enable global OIDC"),
    description: defineText(
      "Turns on the default OIDC sign-in provider when SSO is included for this deployment.",
    ),
    example: "true",
  },
  oidc_provider_url: {
    label: defineText("OIDC provider URL"),
    description: defineText(
      "Base URL for the default identity provider. Tenant-specific SSO can override this per tenant.",
    ),
    example: "https://accounts.google.com",
  },
  oidc_client_id: {
    label: defineText("OIDC client ID"),
    description: defineText("Client ID for the default OIDC provider."),
    example: "client-id",
  },
  oidc_client_secret: {
    label: defineText("OIDC client secret"),
    description: defineText("Client secret for the default OIDC provider."),
    example: "secret",
  },
  oidc_redirect_uri: {
    label: defineText("OIDC redirect URI"),
    description: defineText(
      "Optional callback URL override. Leave blank to use the app default.",
    ),
    example: "https://app.example.com/api/auth/oidc/callback",
  },
  oidc_scopes: {
    label: defineText("OIDC scopes"),
    description: defineText("Scopes requested from the default OIDC provider."),
    example: "openid email profile",
  },
  oidc_auto_create_users: {
    label: defineText("Auto-create users on first SSO login"),
    description: defineText(
      "When on, any user whose IdP account passes domain/group checks gets a local account on first login without manual invitation.",
    ),
    example: "true",
  },
  oidc_require_invitation: {
    label: defineText("Require invitation"),
    description: defineText(
      "When on, SSO users must have a pending invitation row even if they pass domain/group checks. Enforces tighter onboarding control.",
    ),
    example: "false",
  },
  oidc_require_mfa: {
    label: defineText("Require MFA"),
    description: defineText(
      "Reject SSO logins whose id_token lacks an amr claim asserting MFA completion. Pair with oidc_required_amr_values for specific MFA methods.",
    ),
    example: "false",
  },
  oidc_allowed_email_domains: {
    label: defineText("Allowed OIDC email domains"),
    description: defineText(
      "Restrict default OIDC sign-in to these email domains. Empty allows any domain accepted by the identity provider.",
    ),
    example: "example.com, example.org",
  },
  oidc_allowed_google_hd: {
    label: defineText("Allowed Google Workspace domains"),
    description: defineText(
      "Restrict Google OIDC sign-in to these Workspace hosted domains.",
    ),
    example: "example.com",
  },
  oidc_allowed_groups: {
    label: defineText("Allowed OIDC groups"),
    description: defineText(
      "Restrict sign-in to users who belong to at least one listed identity-provider group.",
    ),
    example: "engineering, admins",
  },
  oidc_admin_groups: {
    label: defineText("OIDC admin groups"),
    description: defineText(
      "Users in these identity-provider groups are granted system admin on sign-in.",
    ),
    example: "lodge-admins",
  },
  oidc_groups_claim: {
    label: defineText("OIDC groups claim"),
    description: defineText(
      "Claim name used to read identity-provider group membership.",
    ),
    example: "groups",
  },
  oidc_required_amr_values: {
    label: defineText("Accepted MFA claim values"),
    description: defineText(
      "Authentication method values accepted when Require MFA is enabled.",
    ),
    example: "mfa, otp, hwk",
  },
  auth_idle_timeout_minutes: {
    label: defineText("Session idle timeout (minutes)"),
    description: defineText(
      "How long a session can be idle before the access token is expired and the user must re-authenticate. 0 = never.",
    ),
    example: "60",
  },
  scim_auth_token: {
    label: defineText("SCIM bearer token"),
    description: defineText(
      "Bearer token used by identity-provider SCIM clients to provision users and groups.",
    ),
    example: "secret",
  },
  saml_enabled: {
    label: defineText("Enable SAML"),
    description: defineText(
      "Turns on SAML sign-in when SSO is included for this deployment.",
    ),
    example: "false",
  },
  saml_sp_entity_id: {
    label: defineText("SAML service provider entity ID"),
    description: defineText("Entity ID Lodge presents in SAML metadata."),
    example: "https://app.example.com/api/auth/saml/metadata",
  },
  saml_sp_base_url: {
    label: defineText("SAML public app URL"),
    description: defineText(
      "Public base URL used to build SAML callback and metadata URLs.",
    ),
    example: "https://app.example.com",
  },
  saml_idp_entity_id: {
    label: defineText("SAML identity-provider entity ID"),
    description: defineText("Entity ID from the identity provider metadata."),
    example: "https://idp.example.com/saml",
  },
  saml_idp_sso_url: {
    label: defineText("SAML identity-provider sign-in URL"),
    description: defineText(
      "Redirect URL Lodge sends users to for SAML sign-in.",
    ),
    example: "https://idp.example.com/sso",
  },
  saml_idp_certificate: {
    label: defineText("SAML identity-provider certificate"),
    description: defineText("Certificate used to verify SAML assertions."),
    example: "-----BEGIN CERTIFICATE-----",
  },
  saml_sp_certificate: {
    label: defineText("SAML service provider certificate"),
    description: defineText(
      "Optional certificate Lodge uses for signed SAML requests.",
    ),
    example: "-----BEGIN CERTIFICATE-----",
  },
  saml_sp_private_key: {
    label: defineText("SAML service provider private key"),
    description: defineText(
      "Private key paired with the service provider certificate.",
    ),
    example: "-----BEGIN PRIVATE KEY-----",
  },
  saml_auto_create_users: {
    label: defineText("Auto-create SAML users"),
    description: defineText(
      "When on, SAML users who pass provider checks get a local account on first sign-in.",
    ),
    example: "true",
  },
  saml_allowed_email_domains: {
    label: defineText("Allowed SAML email domains"),
    description: defineText(
      "Restrict SAML sign-in to these email domains. Empty allows any domain accepted by the identity provider.",
    ),
    example: "example.com",
  },
  saml_attr_email: {
    label: defineText("SAML email attribute"),
    description: defineText(
      "SAML attribute used for the user's email address.",
    ),
    example: "mail",
  },
  saml_attr_display_name: {
    label: defineText("SAML display name attribute"),
    description: defineText("SAML attribute used for the user's display name."),
    example: "displayName",
  },
};
