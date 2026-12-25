import { apiFetch } from "@/api/client";

export interface FreeSignupRequest {
  id: string;
  email: string;
  display_name: string;
  company: string;
  role: string;
  team_size: string;
  country_code: string;
  intended_workflow: string;
  terms_version: string;
  verified_at: string | null;
}

export interface FreeSignupAcceptanceResponse {
  signup: FreeSignupRequest & { status: string };
  setup_path: string | null;
  setup_expires_at: string;
  setup_email_sent: boolean;
  setup_email_error: string | null;
}

/** Verified signups an operator can accept as managed organizations (no card). */
export function listVerifiedFreeSignups(): Promise<FreeSignupRequest[]> {
  return apiFetch(
    "/admin/self-serve-signups?status=verified&status=card_pending",
  );
}

/** Signups that one referring organization and app brought through its badge. */
export interface SignupReferralCount {
  /** `resolved` when the code named an app; `unresolved` counts every unknown code. */
  referral_status: "resolved" | "unresolved";
  referral_tenant_id: string | null;
  tenant_name: string | null;
  referral_app_workspace_id: string | null;
  app_name: string | null;
  signups: number;
  provisioned: number;
}

export function listSignupReferrals(): Promise<SignupReferralCount[]> {
  return apiFetch("/admin/self-serve-signups/referrals");
}

export function acceptFreeSignup(
  signupId: string,
): Promise<FreeSignupAcceptanceResponse> {
  return apiFetch(`/admin/self-serve-signups/${signupId}/accept`, {
    method: "POST",
  });
}
