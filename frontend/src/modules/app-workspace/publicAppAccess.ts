import { apiFetch } from "@/api/client";
import { defineSourceText, defineText, type LocalizedText } from "@/lib/i18n";

/**
 * Who may read through a hosted app's link or an external app's id, as the
 * editor shows and changes it. The server validates everything again; the
 * checks here only stop a form from being sent in a shape it would refuse.
 */

export type AccessMode = "link" | "signed_in" | "guest_link" | "organization";
export type IdentityProvider =
  | "supabase"
  | "auth0"
  | "clerk"
  | "firebase"
  | "cognito"
  | "oidc"
  | "custom";
export type KeySource = "jwks_url" | "jwks" | "shared_secret";

export interface SignInSettingsRead {
  provider: IdentityProvider;
  provider_input: Record<string, string>;
  issuer: string;
  audiences: string[];
  key_source: KeySource;
  jwks_url: string | null;
  jwks: Record<string, unknown> | null;
  shared_secret_set: boolean;
  algorithms: string[];
  clock_skew_seconds: number;
  sign_in_url: string | null;
  embed_origins: string[];
  claims: string[];
}

export interface AccessRead {
  mode: AccessMode;
  sign_in: SignInSettingsRead | null;
}

export interface AccessUpdate {
  mode: AccessMode;
  sign_in?: Record<string, unknown>;
  acknowledge_anonymous?: boolean;
}

export interface AccessTestResult {
  ok: boolean;
  derived: {
    issuer: string | null;
    jwks_url: string | null;
    audiences: string[];
    algorithms: string[];
    claims: string[];
  };
  keys: { kid: string | null; kty: string; alg: string | null }[];
  error: string | null;
}

const ASYMMETRIC_ALGORITHMS = ["RS256", "RS384", "RS512", "ES256", "ES384", "PS256"];
const SHARED_SECRET_ALGORITHMS = ["HS256", "HS384", "HS512"];

export interface ProviderPreset {
  value: IdentityProvider;
  label: LocalizedText;
  /** `example` is a sample value shown in the empty field, not copy. */
  inputs: { name: string; label: LocalizedText; example: string }[];
}

export const PROVIDER_PRESETS: readonly ProviderPreset[] = [
  {
    value: "supabase",
    label: defineText("Supabase"),
    inputs: [
      {
        name: "project_url",
        label: defineText("Project URL"),
        example: "https://<project-ref>.supabase.co",
      },
    ],
  },
  {
    value: "auth0",
    label: defineText("Auth0"),
    inputs: [{ name: "domain", label: defineText("Domain"), example: "your-tenant.us.auth0.com" }],
  },
  {
    value: "clerk",
    label: defineText("Clerk"),
    inputs: [
      {
        name: "frontend_api_url",
        label: defineText("Frontend API URL"),
        example: "https://clerk.your-site.com",
      },
    ],
  },
  {
    value: "firebase",
    label: defineText("Firebase Auth"),
    inputs: [{ name: "project_id", label: defineText("Project ID"), example: "your-project-id" }],
  },
  {
    value: "cognito",
    label: defineText("Amazon Cognito"),
    inputs: [
      { name: "region", label: defineText("Region"), example: "us-east-1" },
      { name: "user_pool_id", label: defineText("User pool ID"), example: "us-east-1_AbC123dEf" },
    ],
  },
  {
    value: "oidc",
    label: defineText("OpenID Connect"),
    inputs: [{ name: "issuer", label: defineText("Issuer"), example: "https://login.example.com" }],
  },
  { value: "custom", label: defineText("Your own backend"), inputs: [] },
];

/** The sign-in settings as the form edits them: text in, checked on submit. */
export interface SignInForm {
  provider: IdentityProvider;
  providerInput: Record<string, string>;
  issuer: string;
  audiences: string;
  keySource: KeySource;
  jwksUrl: string;
  jwksText: string;
  sharedSecret: string;
  sharedSecretSet: boolean;
  algorithms: string[];
  clockSkewSeconds: string;
  signInUrl: string;
  embedOrigins: string;
  claims: string;
}

function emptySignInForm(): SignInForm {
  return {
    provider: "supabase",
    providerInput: {},
    issuer: "",
    audiences: "",
    keySource: "jwks_url",
    jwksUrl: "",
    jwksText: "",
    sharedSecret: "",
    sharedSecretSet: false,
    algorithms: ["RS256"],
    clockSkewSeconds: "60",
    signInUrl: "",
    embedOrigins: "",
    claims: "sub, email, name",
  };
}

export function formFromAccess(read: AccessRead | null): SignInForm {
  const settings = read?.sign_in;
  if (!settings) return emptySignInForm();
  return {
    provider: settings.provider,
    providerInput: { ...settings.provider_input },
    issuer: settings.issuer,
    audiences: settings.audiences.join(", "),
    keySource: settings.key_source,
    jwksUrl: settings.jwks_url ?? "",
    jwksText: settings.jwks ? JSON.stringify(settings.jwks, null, 2) : "",
    sharedSecret: "",
    sharedSecretSet: settings.shared_secret_set,
    algorithms: [...settings.algorithms],
    clockSkewSeconds: String(settings.clock_skew_seconds),
    signInUrl: settings.sign_in_url ?? "",
    embedOrigins: settings.embed_origins.join("\n"),
    claims: settings.claims.join(", "),
  };
}

/** Entries typed one per line or separated by commas. */
export function splitList(text: string, separator = /[\s,]+/): string[] {
  return text
    .split(separator)
    .map((item) => item.trim())
    .filter(Boolean);
}

function filledInputs(form: SignInForm): Record<string, string> {
  return Object.fromEntries(
    Object.entries(form.providerInput).filter(([, value]) => value.trim()),
  );
}

export function providerPreset(value: string | undefined): ProviderPreset | undefined {
  return PROVIDER_PRESETS.find((preset) => preset.value === value);
}

/** What anonymous access is called for a kind of app. */
export function anonymousLabel(kind: "hosted" | "external"): LocalizedText {
  return kind === "external" ? defineText("Anyone with the app id") : defineText("Anyone with the link");
}

/** The algorithms a key source allows. */
export function algorithmsFor(keySource: KeySource): string[] {
  return keySource === "shared_secret" ? SHARED_SECRET_ALGORITHMS : ASYMMETRIC_ALGORITHMS;
}

/**
 * The request body for these settings, or the first problem a user must fix.
 * Messages are source text for the caller to translate.
 */
export function signInSettingsFromForm(
  form: SignInForm,
): { settings: Record<string, unknown> } | { problem: string } {
  const audiences = splitList(form.audiences, /[,\n]/);
  const skew = Number(form.clockSkewSeconds);
  if (!form.issuer.trim()) return { problem: defineSourceText("Enter the issuer.") };
  if (!audiences.length) return { problem: defineSourceText("Enter at least one audience.") };
  if (!Number.isInteger(skew) || skew < 0 || skew > 120) {
    return { problem: defineSourceText("Clock skew must be 0 to 120 seconds.") };
  }
  const allowed = algorithmsFor(form.keySource);
  const algorithms = form.algorithms.filter((alg) => allowed.includes(alg));
  if (!algorithms.length) return { problem: defineSourceText("Allow at least one algorithm.") };
  const settings: Record<string, unknown> = {
    provider: form.provider,
    provider_input: filledInputs(form),
    issuer: form.issuer.trim(),
    audiences,
    key_source: form.keySource,
    algorithms,
    clock_skew_seconds: skew,
    embed_origins: splitList(form.embedOrigins, /[\s,]+/),
    claims: splitList(form.claims, /[,\s]+/),
  };
  if (form.signInUrl.trim()) settings.sign_in_url = form.signInUrl.trim();
  if (form.keySource === "jwks_url") {
    if (!form.jwksUrl.trim()) return { problem: defineSourceText("Enter the JWKS URL.") };
    settings.jwks_url = form.jwksUrl.trim();
  } else if (form.keySource === "jwks") {
    try {
      settings.jwks = JSON.parse(form.jwksText) as unknown;
    } catch {
      return { problem: defineSourceText("The key set is not valid JSON.") };
    }
  } else if (form.sharedSecret) {
    settings.shared_secret = form.sharedSecret;
  } else if (!form.sharedSecretSet) {
    return { problem: defineSourceText("Enter the shared secret.") };
  }
  return { settings };
}

/** What a configuration test sends: the preset and the key location. */
export function accessTestBody(form: SignInForm): Record<string, unknown> {
  const body: Record<string, unknown> = {
    provider: form.provider,
    provider_input: filledInputs(form),
    key_source: form.keySource,
  };
  if (form.keySource === "jwks_url" && form.jwksUrl.trim()) body.jwks_url = form.jwksUrl.trim();
  if (form.keySource === "jwks" && form.jwksText.trim()) {
    try {
      body.jwks = JSON.parse(form.jwksText) as unknown;
    } catch {
      body.jwks = form.jwksText;
    }
  }
  if (form.keySource === "shared_secret" && form.sharedSecret) {
    body.shared_secret = form.sharedSecret;
  }
  return body;
}

/** The form with what a preset derived filled in; every value stays editable. */
export function withDerived(form: SignInForm, derived: AccessTestResult["derived"]): SignInForm {
  return {
    ...form,
    issuer: derived.issuer ?? form.issuer,
    jwksUrl: derived.jwks_url ?? form.jwksUrl,
    keySource: derived.jwks_url ? "jwks_url" : form.keySource,
    audiences: derived.audiences.length ? derived.audiences.join(", ") : form.audiences,
    algorithms: derived.algorithms.length ? [...derived.algorithms] : form.algorithms,
    claims: derived.claims.length ? derived.claims.join(", ") : form.claims,
  };
}

export function fetchAccess(path: string, signal?: AbortSignal): Promise<AccessRead> {
  return apiFetch<AccessRead>(path, { signal });
}

export function saveAccess(path: string, body: AccessUpdate): Promise<AccessRead> {
  return apiFetch<AccessRead>(path, { method: "PUT", body: JSON.stringify(body) });
}

export function testAccess(path: string, body: Record<string, unknown>): Promise<AccessTestResult> {
  return apiFetch<AccessTestResult>(path, { method: "POST", body: JSON.stringify(body) });
}

export function workspaceAccessPath(workspaceId: string): string {
  return `/app-workspaces/${encodeURIComponent(workspaceId)}/publication/access`;
}
