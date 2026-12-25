import { defineMessage } from "./catalog";

/** Tiny initial catalog, expanded with auth + admin
 * shell + nav + global keys. Each surface gets its own namespace
 * (``common.*``, ``auth.*``, ``admin.*``, ``nav.*``) so a future
 * translator can scope work to one section.
 *
 * Convention: keys in dot-notation, defaultMessage in plain
 * English. Interpolation placeholders use ``{name}`` syntax.
 */
export const coreMessages = {
  appName: defineMessage("app.name", "Lodge"),

  // Common — shared button labels, generic states.
  loading: defineMessage("common.loading", "Loading"),
  retry: defineMessage("common.retry", "Retry"),
  save: defineMessage("common.save", "Save"),
  cancel: defineMessage("common.cancel", "Cancel"),
  delete: defineMessage("common.delete", "Delete"),
  error: defineMessage("common.error", "Something went wrong"),
  close: defineMessage("common.close", "Close"),
  unexpectedError: defineMessage(
    "common.unexpected_error",
    "An unexpected error occurred.",
  ),
  search: defineMessage("common.search", "Search"),
  openSearch: defineMessage("common.open_search", "Open search"),
  // N03 additions.
  includeArchived: defineMessage("common.include_archived", "Include archived"),
  archived: defineMessage("common.archived", "Archived"),
  open: defineMessage("common.open", "Open"),
  loadingEllipsis: defineMessage("common.loading_ellipsis", "Loading..."),
  language: defineMessage("common.language", "Language"),
  useOrganizationLanguage: defineMessage(
    "common.use_organization_language",
    "Use organization default",
  ),
  languageSaveError: defineMessage(
    "common.language_save_error",
    "Language could not be saved. Try again.",
  ),

  // Auth — login, MFA, sign-out.
  authSignInToBrand: defineMessage(
    "auth.sign_in_to_brand",
    "Sign in to {brand}",
  ),
  authSignInContinue: defineMessage(
    "auth.sign_in_continue",
    "Sign in to continue",
  ),
  authEmail: defineMessage("auth.email", "Email"),
  authPassword: defineMessage("auth.password", "Password"),
  authSignIn: defineMessage("auth.sign_in", "Sign in"),
  authSigningIn: defineMessage("auth.signing_in", "Signing in..."),
  authSignInWith: defineMessage("auth.sign_in_with", "Sign in with {provider}"),
  authSignInWithSso: defineMessage("auth.sign_in_with_sso", "Sign in with SSO"),
  authOr: defineMessage("auth.or", "or"),
  authMfaPrompt: defineMessage(
    "auth.mfa_prompt",
    "Enter the 6-digit code from your authenticator app for {email}, or use a recovery code.",
  ),
  authMfaVerify: defineMessage("auth.mfa_verify", "Verify"),
  authMfaVerifying: defineMessage("auth.mfa_verifying", "Verifying..."),
  authMfaInvalidCode: defineMessage(
    "auth.mfa_invalid_code",
    "Invalid code. Try again.",
  ),
  authSignOut: defineMessage("auth.sign_out", "Sign out"),
  authSystemStatus: defineMessage("auth.system_status", "System status"),

  // Top-bar / admin shell.
  navNotificationSettings: defineMessage(
    "nav.notification_settings",
    "Notification settings",
  ),
  navEmailSenderSettings: defineMessage(
    "nav.email_sender_settings",
    "Email sending",
  ),
  navAdminPanel: defineMessage("nav.admin_panel", "Admin panel"),
  navBackToWorkspace: defineMessage(
    "nav.back_to_workspace",
    "Back to workspace",
  ),
  navHome: defineMessage("nav.home", "Home"),
  navArtifacts: defineMessage("nav.artifacts", "Artifacts"),

  // Admin breadcrumbs — top-level page titles.
  adminBreadcrumb: defineMessage("admin.breadcrumb.admin", "Admin"),
  adminDashboard: defineMessage("admin.breadcrumb.dashboard", "Dashboard"),
  adminProjects: defineMessage("admin.breadcrumb.projects", "Projects"),
  adminUsers: defineMessage("admin.breadcrumb.users", "Users"),
  adminGuests: defineMessage("admin.breadcrumb.guests", "Guests"),
  adminConfig: defineMessage("admin.breadcrumb.config", "Config"),
} as const;
