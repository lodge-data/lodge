import { apiFetch } from "@/api/client";

export interface MfaStatus {
  enrolled: boolean;
  confirmed: boolean;
  last_used_at: string | null;
  recovery_codes_remaining: number;
}

export interface MfaSetup {
  secret: string;
  provisioning_uri: string;
  qr_svg_data_url: string;
  recovery_codes: string[];
}

export function fetchMfaStatus(): Promise<MfaStatus> {
  return apiFetch<MfaStatus>("/auth/mfa/status");
}

export function startMfaSetup(): Promise<MfaSetup> {
  return apiFetch<MfaSetup>("/auth/mfa/setup", { method: "POST" });
}

export function confirmMfaSetup(code: string): Promise<void> {
  return apiFetch<void>("/auth/mfa/confirm", {
    method: "POST",
    body: JSON.stringify({ code }),
  });
}

export function disableMfa(password: string, code: string): Promise<void> {
  return apiFetch<void>("/auth/mfa", {
    method: "DELETE",
    body: JSON.stringify({ password, code }),
  });
}
