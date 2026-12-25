import type { ReactNode } from "react";
import { IconPlugConnected, IconWand } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useI18n } from "@/lib/i18n";
import { SecretInput } from "@/modules/admin/adminFormControls";
import {
  algorithmsFor,
  anonymousLabel,
  providerPreset,
  PROVIDER_PRESETS,
  splitList,
  type AccessMode,
  type AccessTestResult,
  type KeySource,
  type SignInForm,
} from "./publicAppAccess";

/** The steps of the access walkthrough (PublicAppAccessWalkthrough). */

const FIELD = "space-y-1 text-xs";
const LABEL = "block font-medium text-foreground";
const SELECT = "h-8 w-full rounded border border-border bg-background px-2 text-sm";
export const TEXTAREA =
  "min-h-24 w-full rounded border border-border bg-background px-2 py-1 font-mono text-xs";

export function ModeStep({
  kind,
  mode,
  onMode,
  acknowledged,
  onAcknowledged,
}: {
  kind: "hosted" | "external";
  mode: AccessMode;
  onMode: (mode: AccessMode) => void;
  acknowledged: boolean;
  onAcknowledged: (value: boolean) => void;
}) {
  const { t: i18nT } = useI18n();
  const options: { value: AccessMode; label: string; detail: string }[] = [
    {
      value: "signed_in",
      label: i18nT("Signed-in users of your app"),
      detail: i18nT(
        "People sign in with your app's own accounts (Supabase, Auth0, Clerk, Firebase, Cognito or your own). Lodge checks their sign-in on every request.",
      ),
    },
    ...(kind === "hosted"
      ? [
          {
            value: "organization" as const,
            label: i18nT("People in your organization, signed in to Lodge"),
            detail: i18nT(
              "Members of your organization sign in with their Lodge account, including on your own domain. Each reads as themselves, so what they can see follows their access.",
            ),
          },
          {
            value: "guest_link" as const,
            label: i18nT("Guests you invite, signed in by an emailed link"),
            detail: i18nT(
              "Athletes, parents, customers and other outside people you invite by email sign in with a link Lodge sends them. No identity provider is needed. Each reads as themselves.",
            ),
          },
        ]
      : []),
    {
      value: "link",
      label:
        i18nT(anonymousLabel(kind)),
      detail:
        kind === "external"
          ? i18nT(
              "No sign-in. The app id ships in your app's code, so anyone can read what this app reads.",
            )
          : i18nT("No sign-in. Anyone holding the link can open the app."),
    },
  ];
  return (
    <div className="space-y-3 text-sm" role="radiogroup">
      {options.map((option) => (
        <label
          key={option.value}
          className="flex cursor-pointer items-start gap-2 rounded border border-border px-3 py-2"
        >
          <input
            type="radio"
            name="public-app-access-mode"
            className="mt-1"
            checked={mode === option.value}
            onChange={() => onMode(option.value)}
          />
          <span>
            <span className="block font-medium">{option.label}</span>
            <span className="block text-xs text-muted-foreground">{option.detail}</span>
          </span>
        </label>
      ))}
      <p className="text-xs text-muted-foreground">
        {i18nT(
          "Each signed-in person reads as themselves: only what their own access allows, never more than a viewer of this project, and nothing marked for restricted or no-public use. A visitor who is not signed in reads only records open to everyone.",
        )}
      </p>
      {kind === "external" && mode === "link" ? (
        <label className="flex items-start gap-2 rounded border border-amber-500/50 bg-amber-500/10 px-3 py-2 text-xs">
          <input
            type="checkbox"
            className="mt-0.5"
            checked={acknowledged}
            onChange={(event) => onAcknowledged(event.target.checked)}
          />
          <span>
            {i18nT(
              "I understand that anyone with this app id can read this project's published data without signing in.",
            )}
          </span>
        </label>
      ) : null}
    </div>
  );
}

export function ProviderStep({
  form,
  set,
  onTest,
  test,
  busy,
}: {
  form: SignInForm;
  set: <K extends keyof SignInForm>(key: K, value: SignInForm[K]) => void;
  onTest: (fill: boolean) => Promise<void>;
  test: AccessTestResult | null;
  busy: boolean;
}) {
  const { t: i18nT } = useI18n();
  const preset = providerPreset(form.provider) ?? PROVIDER_PRESETS[0];
  const allowed = algorithmsFor(form.keySource);
  return (
    <div className="space-y-3 text-sm">
      <div className="grid gap-3 sm:grid-cols-2">
        <label className={FIELD}>
          <span className={LABEL}>{i18nT("Identity provider")}</span>
          <select
            className={SELECT}
            value={form.provider}
            onChange={(event) => {
              set("provider", event.target.value as SignInForm["provider"]);
              set("providerInput", {});
            }}
          >
            {PROVIDER_PRESETS.map((option) => (
              <option key={option.value} value={option.value}>
                {i18nT(option.label)}
              </option>
            ))}
          </select>
        </label>
        {preset.inputs.map((input) => (
          <label key={input.name} className={FIELD}>
            <span className={LABEL}>{i18nT(input.label)}</span>
            <Input
              value={form.providerInput[input.name] ?? ""}
              placeholder={input.example}
              onChange={(event) =>
                set("providerInput", { ...form.providerInput, [input.name]: event.target.value })
              }
            />
          </label>
        ))}
      </div>
      {preset.inputs.length ? (
        <Button type="button" variant="outline" size="sm" disabled={busy} onClick={() => void onTest(true)}>
          <IconWand />
          {i18nT("Fill in from {value0}", { value0: i18nT(preset.label) })}
        </Button>
      ) : null}
      <div className="grid gap-3 sm:grid-cols-2">
        <label className={FIELD}>
          <span className={LABEL}>{i18nT("Issuer (exact)")}</span>
          <Input value={form.issuer} onChange={(event) => set("issuer", event.target.value)} />
        </label>
        <label className={FIELD}>
          <span className={LABEL}>{i18nT("Audiences (comma-separated)")}</span>
          <Input value={form.audiences} onChange={(event) => set("audiences", event.target.value)} />
        </label>
        <label className={FIELD}>
          <span className={LABEL}>{i18nT("Signing keys")}</span>
          <select
            className={SELECT}
            value={form.keySource}
            onChange={(event) => {
              const keySource = event.target.value as KeySource;
              set("keySource", keySource);
              set("algorithms", [algorithmsFor(keySource)[0]]);
            }}
          >
            <option value="jwks_url">{i18nT("JWKS URL (recommended)")}</option>
            <option value="jwks">{i18nT("JWKS pasted here")}</option>
            <option value="shared_secret">{i18nT("Shared secret (HS256, legacy)")}</option>
          </select>
        </label>
        <label className={FIELD}>
          <span className={LABEL}>{i18nT("Clock skew (seconds, 0 to 120)")}</span>
          <Input
            inputMode="numeric"
            value={form.clockSkewSeconds}
            onChange={(event) => set("clockSkewSeconds", event.target.value)}
          />
        </label>
      </div>
      {form.keySource === "jwks_url" ? (
        <label className={FIELD}>
          <span className={LABEL}>{i18nT("JWKS URL")}</span>
          <Input value={form.jwksUrl} onChange={(event) => set("jwksUrl", event.target.value)} />
        </label>
      ) : form.keySource === "jwks" ? (
        <label className={FIELD}>
          <span className={LABEL}>{i18nT("JWKS (public keys only)")}</span>
          <textarea
            className={TEXTAREA}
            value={form.jwksText}
            onChange={(event) => set("jwksText", event.target.value)}
          />
        </label>
      ) : (
        <div className="space-y-2">
          <p className="rounded border border-amber-500/50 bg-amber-500/10 px-3 py-2 text-xs">
            {i18nT(
              "Prefer signing keys: whoever holds a shared secret can create sign-ins for any user. Use it only while your provider still signs with one (for example a Supabase project on its legacy JWT secret).",
            )}
          </p>
          <SecretInput
            id="public-app-shared-secret"
            label={i18nT("Shared secret")}
            value={form.sharedSecret}
            minLength={32}
            showGenerate={false}
            placeholder={
              form.sharedSecretSet ? i18nT("Saved. Enter a new secret to replace it.") : ""
            }
            onChange={(value) => set("sharedSecret", value)}
          />
        </div>
      )}
      <fieldset className="flex flex-wrap gap-3 text-xs">
        <legend className={`${LABEL} mb-1`}>{i18nT("Allowed algorithms")}</legend>
        {allowed.map((alg) => (
          <label key={alg} className="flex items-center gap-1">
            <input
              type="checkbox"
              checked={form.algorithms.includes(alg)}
              onChange={(event) =>
                set(
                  "algorithms",
                  event.target.checked
                    ? [...form.algorithms, alg]
                    : form.algorithms.filter((value) => value !== alg),
                )
              }
            />
            {alg}
          </label>
        ))}
      </fieldset>
      <Button type="button" variant="outline" size="sm" disabled={busy} onClick={() => void onTest(false)}>
        <IconPlugConnected />
        {i18nT("Test configuration")}
      </Button>
      {test ? <TestResult result={test} /> : null}
    </div>
  );
}

export function ReviewStep({
  kind,
  mode,
  form,
  extra,
}: {
  kind: "hosted" | "external";
  mode: AccessMode;
  form: SignInForm;
  extra: ReactNode;
}) {
  const { t: i18nT } = useI18n();
  const preset = providerPreset(form.provider);
  const rows: [string, string][] =
    mode === "link"
      ? [[i18nT("Who can use it"), i18nT(anonymousLabel(kind))]]
      : mode === "guest_link"
        ? [[i18nT("Who can use it"), i18nT("Guests you invite, signed in by an emailed link")]]
        : mode === "organization"
          ? [
              [
                i18nT("Who can use it"),
                i18nT("People in your organization, signed in to Lodge"),
              ],
            ]
          : [
          [i18nT("Who can use it"), i18nT("Signed-in users of your app")],
          [i18nT("Identity provider"), preset ? i18nT(preset.label) : form.provider],
          [i18nT("Issuer"), form.issuer],
          [i18nT("Audiences"), form.audiences],
          [
            i18nT("Signing keys"),
            form.keySource === "jwks_url"
              ? form.jwksUrl
              : form.keySource === "jwks"
                ? i18nT("Pasted key set")
                : form.sharedSecret
                  ? i18nT("New shared secret")
                  : i18nT("Saved shared secret"),
          ],
          [i18nT("Allowed algorithms"), form.algorithms.join(", ")],
          ...(kind === "hosted"
            ? ([
                [i18nT("Sign-in page"), form.signInUrl || i18nT("None")],
                [i18nT("Embedding sites"), splitList(form.embedOrigins).join(", ") || i18nT("None")],
              ] as [string, string][])
            : []),
          [i18nT("Claims the app may read"), form.claims],
        ];
  return (
    <div className="space-y-3 text-sm">
      <dl className="grid grid-cols-[minmax(0,10rem)_minmax(0,1fr)] gap-x-3 gap-y-1 text-xs">
        {rows.map(([label, value]) => (
          <div key={label} className="contents">
            <dt className="text-muted-foreground">{label}</dt>
            <dd className="break-all">{value}</dd>
          </div>
        ))}
      </dl>
      {extra}
    </div>
  );
}

function TestResult({ result }: { result: AccessTestResult }) {
  const { t: i18nT } = useI18n();
  if (!result.ok) {
    return (
      <p role="alert" className="break-words text-xs text-destructive">
        {result.error}
      </p>
    );
  }
  return (
    <div role="status" className="max-h-40 space-y-1 overflow-y-auto text-xs">
      {result.derived.issuer ? (
        <p className="break-all">
          {i18nT("Issuer: {value0}", { value0: result.derived.issuer })}
        </p>
      ) : null}
      {result.derived.jwks_url ? (
        <p className="break-all">
          {i18nT("Keys from: {value0}", { value0: result.derived.jwks_url })}
        </p>
      ) : null}
      {result.keys.length ? (
        <ul className="space-y-0.5">
          {result.keys.map((key, index) => (
            <li key={`${key.kid ?? "no-kid"}-${index}`} className="break-all font-mono">
              {key.kid ?? i18nT("(no key id)")} · {key.kty}
              {key.alg ? ` · ${key.alg}` : ""}
            </li>
          ))}
        </ul>
      ) : (
        <p>{i18nT("The shared secret is set. Lodge will check tokens with it.")}</p>
      )}
    </div>
  );
}

export function HandoffStep({
  form,
  set,
  kind,
}: {
  form: SignInForm;
  set: <K extends keyof SignInForm>(key: K, value: SignInForm[K]) => void;
  kind: "hosted" | "external";
}) {
  const { t: i18nT } = useI18n();
  return (
    <div className="space-y-3 text-sm">
      {kind === "hosted" ? (
        <>
          <label className={FIELD}>
            <span className={LABEL}>{i18nT("Sign-in page (https)")}</span>
            <Input
              value={form.signInUrl}
              placeholder="https://your-app.example.com/lodge-sign-in"
              onChange={(event) => set("signInUrl", event.target.value)}
            />
            <span className="block text-muted-foreground">
              {i18nT(
                "Lodge sends signed-out users here with return_to and state. Send them back to return_to with #lodge_token=TOKEN&state=STATE in the address.",
              )}
            </span>
          </label>
          <label className={FIELD}>
            <span className={LABEL}>{i18nT("Sites that may embed the app (one https origin per line)")}</span>
            <textarea
              className={TEXTAREA}
              value={form.embedOrigins}
              placeholder="https://your-app.example.com"
              onChange={(event) => set("embedOrigins", event.target.value)}
            />
          </label>
        </>
      ) : null}
      <label className={FIELD}>
        <span className={LABEL}>{i18nT("Claims the app may read (comma-separated)")}</span>
        <Input value={form.claims} onChange={(event) => set("claims", event.target.value)} />
        <span className="block text-muted-foreground">
          {i18nT("getViewer() returns these claims from the user's verified token, and nothing else.")}
        </span>
      </label>
    </div>
  );
}
