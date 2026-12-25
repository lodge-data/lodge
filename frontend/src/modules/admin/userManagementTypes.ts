export interface User {
  id: string;
  email: string;
  display_name: string;
  is_active: boolean;
  is_admin: boolean;
  tenant_id: string | null;
  auth_provider: string;
  force_password_change: boolean;
}

export interface SetupLinkState {
  email: string;
  /** Null when the invite was emailed: the server never echoes an
   * emailed token back, so there is nothing to copy. */
  url: string | null;
  expires_at: string;
  /** True when the deployment emailed the link to the user; the banner
   * then reads as confirmation instead of a copy-this-link prompt. */
  emailSent: boolean;
}
