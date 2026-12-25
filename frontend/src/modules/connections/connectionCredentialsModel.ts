import type { ConnectorFieldSchema, ConnectorTypeSpec } from "@/api/types";
import { titleFor } from "@/modules/admin/connectors/schemaForm/schemaUtils";

export type SignIn = "fields" | "provider" | "none";

export interface CredentialSettingField {
  key: string;
  title: string;
  description?: string;
  required: boolean;
}

export interface CredentialSecretField extends CredentialSettingField {
  saved: boolean;
}

export interface CredentialsForm {
  /** Config key that picks the sign-in scheme, when the type has several. */
  selector: string | null;
  schemeOptions: { value: string; label: string }[];
  settings: CredentialSettingField[];
  secrets: CredentialSecretField[];
}

function field(
  schema: Record<string, ConnectorFieldSchema> | undefined,
  key: string,
  required: boolean,
): CredentialSettingField {
  const prop = schema?.[key] ?? { type: "string" };
  return {
    key,
    title: titleFor(key, prop),
    description: prop.description,
    required,
  };
}

/** How a connection of this type signs in, from its spec alone. */
export function signInFor(spec: ConnectorTypeSpec | undefined): SignIn {
  if (!spec) return "none";
  if (spec.supports_oauth) return "provider";
  return Object.keys(spec.credentials_schema.properties ?? {}).length > 0
    ? "fields"
    : "none";
}

/** The sign-in scheme `settings` select, or the type's default (its first). */
export function currentScheme(
  spec: ConnectorTypeSpec,
  settings: Record<string, unknown>,
): string | null {
  const auth = spec.auth;
  if (!auth) return null;
  const chosen = settings[auth.selector];
  if (typeof chosen === "string" && chosen in auth.schemes) return chosen;
  return Object.keys(auth.schemes)[0] ?? null;
}

/** The fields to show for `scheme`: only what that scheme uses, each marked
 *  required or not, and each secret marked saved when Lodge holds a value. */
export function credentialsForm(
  spec: ConnectorTypeSpec,
  scheme: string | null,
  saved: string[],
): CredentialsForm {
  const configProps = spec.config_schema.properties;
  const credentialProps = spec.credentials_schema.properties ?? {};
  const savedKeys = new Set(saved);
  const auth = spec.auth;
  if (!auth || scheme === null) {
    const required = new Set(spec.credentials_schema.required ?? []);
    return {
      selector: null,
      schemeOptions: [],
      settings: [],
      secrets: Object.keys(credentialProps).map((key) => ({
        ...field(credentialProps, key, required.has(key)),
        saved: savedKeys.has(key),
      })),
    };
  }
  const chosen = auth.schemes[scheme];
  return {
    selector: auth.selector,
    schemeOptions: Object.entries(auth.schemes).map(([value, option]) => ({
      value,
      label: option.title,
    })),
    settings: [
      ...chosen.settings.map((key) => field(configProps, key, true)),
      ...chosen.optional_settings.map((key) => field(configProps, key, false)),
    ],
    secrets: chosen.credentials.map((key) => ({
      ...field(credentialProps, key, true),
      saved: savedKeys.has(key),
    })),
  };
}

/** A title as it reads mid-sentence, keeping a leading acronym ("API key"). */
function inSentence(title: string): string {
  return /^[A-Z]{2}/.test(title)
    ? title
    : title.charAt(0).toLowerCase() + title.slice(1);
}

/** Titles of required fields that are still empty, as they read mid-sentence:
 *  a required secret is satisfied by a saved value, a required setting only
 *  by a typed one. */
export function missingFields(
  form: CredentialsForm,
  settings: Record<string, string>,
  secrets: Record<string, string>,
): string[] {
  const missing: string[] = [];
  for (const item of form.settings)
    if (item.required && !(settings[item.key] ?? "").trim())
      missing.push(inSentence(item.title));
  for (const item of form.secrets)
    if (item.required && !item.saved && !(secrets[item.key] ?? "").trim())
      missing.push(inSentence(item.title));
  return missing;
}

export interface CredentialsRotationBody {
  credentials: Record<string, string>;
  keep_existing: boolean;
  auth_settings?: Record<string, string>;
}

/** The POST body: only secrets the person typed (the rest stay as stored),
 *  and only sign-in settings that differ from what is saved. */
export function rotationBody(
  form: CredentialsForm,
  initialSettings: Record<string, string>,
  settings: Record<string, string>,
  secrets: Record<string, string>,
): CredentialsRotationBody {
  const credentials: Record<string, string> = {};
  for (const item of form.secrets) {
    const value = (secrets[item.key] ?? "").trim();
    if (value) credentials[item.key] = value;
  }
  const keys = [
    ...(form.selector ? [form.selector] : []),
    ...form.settings.map((item) => item.key),
  ];
  const changed: Record<string, string> = {};
  for (const key of keys) {
    const after = settings[key] ?? "";
    if (after !== (initialSettings[key] ?? "")) changed[key] = after;
  }
  return {
    credentials,
    keep_existing: true,
    ...(Object.keys(changed).length > 0 && { auth_settings: changed }),
  };
}
