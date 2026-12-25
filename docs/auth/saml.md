# SAML 2.0 SSO

Lodge supports SP-initiated SAML sign-in for enterprise identity providers that
do not use OIDC. SAML handles browser sign-in only; use
[SCIM provisioning](scim.md) for IdP-driven user and group lifecycle.

## Configuration

Set these values in **Admin -> Config -> Auth** or through the corresponding
runtime settings API:

| Setting | Purpose |
| --- | --- |
| `saml_enabled` | Enables the SAML login route. |
| `saml_sp_entity_id` | Entity ID Lodge presents in SAML metadata. |
| `saml_sp_base_url` | Public Lodge base URL used to build metadata and ACS URLs. |
| `saml_idp_entity_id` | Identity-provider entity ID. |
| `saml_idp_sso_url` | IdP sign-in URL Lodge redirects users to. |
| `saml_idp_certificate` | IdP certificate used to verify assertions. |
| `saml_auto_create_users` | Allows first successful SAML sign-in to create the local user. |
| `saml_allowed_email_domains` | Optional comma-separated email-domain allowlist. |
| `saml_attr_email` | Assertion attribute used as the user's email. |
| `saml_attr_display_name` | Assertion attribute used as the user's display name. |

Optional SP signing uses `saml_sp_certificate` and `saml_sp_private_key`.

## IdP setup

1. Configure the IdP application with the ACS URL:
   `<BASE>/api/auth/saml/acs`.
2. Configure the IdP application with the SP entity ID from
   `saml_sp_entity_id`.
3. Map the email and display-name attributes to the configured Lodge
   attribute names.
4. Enable `saml_allowed_email_domains` unless the deployment is single-tenant
   and the IdP app is already tenant-restricted.
5. Test with `GET <BASE>/api/auth/saml/login`.

The callback issues the same Lodge browser cookies as local and OIDC sign-in.
Every accepted SAML user has `auth_provider="saml"` on the user row, which is
included in admin user management and audit evidence.
