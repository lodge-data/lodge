import type { LocalizedText } from "@/lib/i18n";
/**
 * Public dataset landing page — no auth required.
 *
 * Redeems a share-link token issued by an admin and renders a
 * citable read-only landing page for the underlying publication.
 * The token IS the access credential; no cookies/session state are
 * involved so the page works for anonymous external readers landing
 * via a copied URL.
 *
 * What this page renders that the embed page doesn't:
 *
 * - The full citation block (DOI, license, creators, subjects, year)
 * - Provenance: source workspace name, parent publication, pinned
 *   version metadata when the publication was pinned to an
 *   asset_versions snapshot at publish time
 * - License surfaced prominently (a citation page's most-asked
 *   field after author + year)
 * - A files / source-type discriminator so a reader knows what kind
 *   of dataset they're citing (network, document workspace,
 *   spreadsheet, or transform)
 *
 * Route: /share/:token (outside RequireAuth in App.tsx)
 *
 * Password handling: if the token has a password, the public-redeem
 * endpoint returns 401. This page surfaces a password form and
 * re-fetches with the password in the X-Share-Password header (NOT
 * the URL — URLs land in browser history + access logs).
 */

import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { BASE_URL } from "@/api/client";
import { defineSourceText, defineText, useI18n } from "@/lib/i18n";

interface SharePayload {
  asset_kind: string;
  asset_id: string;
  label: string;
  description: string | null;
  expires_at: string | null;
  // Publication enrichment — None for non-publication kinds.
  source_name_at_publish: string | null;
  source_type: string | null;
  citation_metadata: CitationMetadata | null;
  parent_publication_id: string | null;
  pinned_version: PinnedVersion | null;
  // Row insert time on PublishedDataset — surfaced under its
  // honest name. PublishedDataset has no separate publish-event
  // timestamp; the row's insert time IS the publish time.
  created_at: string | null;
  // Tenant branding — null when the asset has no tenant
  // binding (operator hasn't configured branding yet); the page
  // falls back to neutral Lodge defaults in that case.
  branding: TenantBranding | null;
}

interface TenantBranding {
  display_name: string | null;
  logo_url: string | null;
  primary_color: string | null;
  accent_color: string | null;
  background_color: string | null;
  foreground_color: string | null;
  card_color: string | null;
  muted_color: string | null;
  border_color: string | null;
  destructive_color: string | null;
  default_locale: string | null;
  default_theme: string | null;
}

interface CitationMetadata {
  title?: string;
  description?: string;
  creators?: Array<{ name: string; orcid?: string }>;
  publisher?: string;
  publication_year?: number;
  resource_type?: string;
  doi?: string;
  license?: string;
  subjects?: string[];
  related_identifiers?: Array<{ relation_type: string; identifier: string }>;
}

interface PinnedVersion {
  version_id: string;
  version_number: number;
  captured_at: string;
  asset_kind: string;
  label: string | null;
}

type LoadState =
  | { kind: "loading" }
  | { kind: "needs_password"; lastError?: string }
  | { kind: "loaded"; payload: SharePayload }
  | { kind: "error" };

async function redeemToken(
  token: string,
  password: string | null,
  signal: AbortSignal,
): Promise<SharePayload> {
  const headers: HeadersInit = {};
  if (password) headers["X-Share-Password"] = password;
  const res = await fetch(
    `${BASE_URL}/share-links/${encodeURIComponent(token)}`,
    { signal, headers },
  );
  if (res.status === 401) {
    throw Object.assign(new Error(defineSourceText("password required")), { code: 401 });
  }
  if (!res.ok) {
    throw Object.assign(new Error(defineSourceText("not found")), { code: res.status });
  }
  return res.json() as Promise<SharePayload>;
}

const SOURCE_TYPE_LABEL: Record<string, LocalizedText> = {
  network: defineText("Network workspace"),
  document_workspace: defineText("Document workspace"),
  spreadsheet: defineText("Spreadsheet"),
  transform: defineText("Transform"),
};

export function SharePage() {
  const { t: i18nT } = useI18n();
  const { token } = useParams<{ token: string }>();
  const [state, setState] = useState<LoadState>({ kind: "loading" });

  useEffect(() => {
    if (!token) {
      return;
    }
    const controller = new AbortController();
    redeemToken(token, null, controller.signal)
      .then((payload) => setState({ kind: "loaded", payload }))
      .catch((e: unknown) => {
        if (e instanceof Error && e.name === "AbortError") return;
        const code = (e as { code?: number }).code;
        if (code === 401) {
          setState({ kind: "needs_password" });
        } else {
          setState({ kind: "error" });
        }
      });
    return () => controller.abort();
  }, [token]);

  const handleSubmitPassword = async (password: string) => {
    if (!token) return;
    setState({ kind: "loading" });
    try {
      const payload = await redeemToken(
        token,
        password,
        new AbortController().signal,
      );
      setState({ kind: "loaded", payload });
    } catch (e: unknown) {
      const code = (e as { code?: number }).code;
      if (code === 401) {
        setState({ kind: "needs_password", lastError: "Incorrect password." });
      } else {
        setState({ kind: "error" });
      }
    }
  };

  if (!token || state.kind === "error") {
    return (
      <CenteredPanel>
        <div className="text-4xl text-muted-foreground">404</div>
        <div className="mt-3 text-sm text-muted-foreground">
          {i18nT(
            "This share link is unavailable, has expired, or was revoked.",
          )}
        </div>
      </CenteredPanel>
    );
  }

  if (state.kind === "loading") {
    return (
      <CenteredPanel>
        <div className="h-6 w-6 animate-spin rounded-full border-2 border-muted border-t-foreground" />
      </CenteredPanel>
    );
  }

  if (state.kind === "needs_password") {
    return (
      <CenteredPanel>
        <PasswordForm onSubmit={handleSubmitPassword} error={state.lastError} />
      </CenteredPanel>
    );
  }

  return <LandingPage payload={state.payload} />;
}

function CenteredPanel({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex min-h-screen items-center justify-center bg-background p-6">
      <div className="max-w-md text-center">{children}</div>
    </div>
  );
}

function PasswordForm({
  onSubmit,
  error,
}: {
  onSubmit: (password: string) => void;
  error?: string;
}) {
  const { t: i18nT } = useI18n();
  const [value, setValue] = useState("");
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        onSubmit(value);
      }}
      className="flex flex-col gap-3"
      aria-labelledby="share-password-heading"
    >
      <div id="share-password-heading" className="text-sm text-foreground">
        {i18nT("This share link is password-protected.")}
      </div>
      {/* Visible label keeps the form accessible for users with
          screen readers + voice-control. ``htmlFor`` ties it to the
          input. */}
      <label htmlFor="share-password-input" className="sr-only">
        {i18nT("Password")}
      </label>
      <input
        id="share-password-input"
        type="password"
        value={value}
        onChange={(e) => setValue(e.target.value)}
        autoFocus
        className="rounded border border-input bg-background px-3 py-2 text-sm focus:border-ring focus:outline-none"
        placeholder={i18nT("Password")}
        aria-invalid={error ? "true" : undefined}
        aria-describedby={error ? "share-password-error" : undefined}
      />
      {/* aria-live="polite" so screen readers announce the
          incorrect-password feedback without stealing focus from
          the input the user is about to retry. */}
      <div
        id="share-password-error"
        role="status"
        aria-live="polite"
        className="min-h-[1rem] text-xs text-destructive"
      >
        {error ?? ""}
      </div>
      <button
        type="submit"
        className="rounded bg-primary px-3 py-2 text-sm font-medium text-primary-foreground hover:bg-primary/90"
      >
        {i18nT("Unlock")}
      </button>
    </form>
  );
}

function LandingPage({ payload }: { payload: SharePayload }) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const meta = payload.citation_metadata;
  const title = meta?.title ?? payload.label;
  const subtitle = payload.source_name_at_publish;
  const sourceTypeLabel = payload.source_type
    ? i18nT(SOURCE_TYPE_LABEL[payload.source_type] ?? payload.source_type)
    : null;
  const branding = payload.branding;
  // Locale flows into <html lang> for assistive tech + into the
  // toLocaleDateString calls below so dates render in the
  // viewer's expected format. Fallback to "en" when the tenant
  // hasn't picked one.
  const locale = branding?.default_locale ?? "en";
  // Apply tenant's brand-color overrides via inline CSS variables on
  // the page root. Lodge's existing Tailwind theme reads --primary,
  // --accent, --card, --muted, --border, --destructive,
  // --background, and --foreground so the overrides cascade through
  // every themed surface without per-element wiring. Mirrors the
  // backend whitelist: every public branding field flows.
  const styleOverrides: React.CSSProperties = {};
  const overrides = styleOverrides as Record<string, string>;
  if (branding?.primary_color) overrides["--primary"] = branding.primary_color;
  if (branding?.accent_color) overrides["--accent"] = branding.accent_color;
  if (branding?.background_color)
    overrides["--background"] = branding.background_color;
  if (branding?.foreground_color)
    overrides["--foreground"] = branding.foreground_color;
  if (branding?.card_color) overrides["--card"] = branding.card_color;
  if (branding?.muted_color) overrides["--muted"] = branding.muted_color;
  if (branding?.border_color) overrides["--border"] = branding.border_color;
  if (branding?.destructive_color)
    overrides["--destructive"] = branding.destructive_color;

  // <html lang> management: capture the app default ONCE on mount
  // and restore on unmount; apply locale changes in a separate
  // effect. The naive single-effect pattern (capture + apply +
  // restore on cleanup) writes the captured intermediate value on
  // re-renders, which silently corrupts the lang attribute when the
  // token changes via React Router's in-place param update without
  // remounting the component.
  useEffect(() => {
    const appDefault = document.documentElement.lang;
    return () => {
      document.documentElement.lang = appDefault;
    };
  }, []);
  useEffect(() => {
    document.documentElement.lang = locale;
  }, [locale]);

  return (
    <div
      className="flex min-h-screen flex-col bg-background"
      style={styleOverrides}
      lang={locale}
    >
      <BrandingHeader branding={branding} />

      <main
        id="share-main"
        className="mx-auto w-full max-w-3xl flex-1 px-6 py-10"
        // Skip-to-content target for keyboard users. The focus
        // outline is visible because we don't strip it; CSS
        // focus-visible state takes over when the user tabs.
        tabIndex={-1}
      >
        <h1 className="text-2xl font-semibold text-foreground">{title}</h1>

        {sourceTypeLabel && (
          <div className="mt-1 text-xs uppercase tracking-wide text-muted-foreground">
            {sourceTypeLabel}
          </div>
        )}

        {subtitle && (
          <p className="mt-2 text-sm text-muted-foreground">
            {i18nRich("Source: {value0}", { value0: subtitle })}
          </p>
        )}

        {(payload.description ?? meta?.description) && (
          <p className="mt-4 text-sm leading-relaxed text-foreground/80">
            {payload.description ?? meta?.description}
          </p>
        )}

        <CitationBlock meta={meta} />

        <ProvenanceBlock payload={payload} />

        <FooterMeta payload={payload} locale={locale} />
      </main>

      <BrandingFooter branding={branding} />
    </div>
  );
}

function BrandingHeader({ branding }: { branding: TenantBranding | null }) {
  const { t: i18nT } = useI18n();
  // Show the tenant's logo + display name in a banner above the
  // landing page so an external visitor sees the customer's
  // brand, not Lodge's. Falls back to a neutral Lodge bar when
  // branding is unconfigured (no logo + no display_name).
  if (!branding || (!branding.logo_url && !branding.display_name)) {
    return null;
  }
  return (
    <header
      role="banner"
      data-testid="share-branding-header"
      className="border-b border-border bg-card"
    >
      <div className="mx-auto flex w-full max-w-3xl items-center gap-3 px-6 py-3">
        {branding.logo_url && (
          <img
            src={branding.logo_url}
            alt={
              branding.display_name
                ? i18nT("{value0} logo", { value0: branding.display_name })
                : i18nT("Organization logo")
            }
            className="h-8 w-auto"
          />
        )}
        {branding.display_name && (
          <span className="text-sm font-medium text-foreground">
            {branding.display_name}
          </span>
        )}
      </div>
    </header>
  );
}

function BrandingFooter({ branding }: { branding: TenantBranding | null }) {
  // The footer always renders so the page has a clear bottom
  // edge. When a tenant brand is configured, "Shared via X"
  // attributes the source; otherwise default to "Shared via
  // Lodge".
  const attribution = branding?.display_name
    ? `Shared via ${branding.display_name}`
    : "Shared via Lodge";
  return (
    <footer
      role="contentinfo"
      className="border-t border-border px-6 py-3 text-center text-xs text-muted-foreground"
    >
      {attribution}
    </footer>
  );
}

function CitationBlock({ meta }: { meta: CitationMetadata | null }) {
  const { t: i18nT } = useI18n();
  if (!meta) return null;
  const rows: Array<[string, React.ReactNode]> = [];
  if (meta.creators && meta.creators.length > 0) {
    rows.push(["Authors", meta.creators.map((c) => c.name).join(", ")]);
  }
  if (meta.publication_year) rows.push(["Year", String(meta.publication_year)]);
  if (meta.publisher) rows.push(["Publisher", meta.publisher]);
  if (meta.doi) rows.push(["DOI", <code key="doi">{meta.doi}</code>]);
  if (meta.license) rows.push(["License", meta.license]);
  if (meta.subjects && meta.subjects.length > 0) {
    rows.push(["Topics", meta.subjects.join(", ")]);
  }
  if (meta.resource_type) {
    rows.push(["Type", meta.resource_type.replaceAll("_", " ")]);
  }
  if (rows.length === 0) return null;

  return (
    <section
      data-testid="share-citation"
      className="mt-6 space-y-2 rounded-lg border border-border bg-muted/40 px-4 py-4 text-sm"
    >
      <h2 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
        {i18nT("Citation")}
      </h2>
      <dl className="grid grid-cols-[8rem_1fr] gap-x-3 gap-y-1.5">
        {rows.map(([label, value]) => (
          <div key={label} className="contents">
            <dt className="text-foreground">{label}</dt>
            <dd className="text-muted-foreground">{value}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

function ProvenanceBlock({ payload }: { payload: SharePayload }) {
  const { t: i18nT } = useI18n();
  const hasParent = payload.parent_publication_id != null;
  const hasPin = payload.pinned_version != null;
  if (!hasParent && !hasPin) return null;

  return (
    <section
      data-testid="share-provenance"
      className="mt-6 space-y-2 rounded-lg border border-border px-4 py-4 text-sm"
    >
      <h2 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
        {i18nT("Provenance")}
      </h2>
      <dl className="grid grid-cols-[8rem_1fr] gap-x-3 gap-y-1.5">
        {hasParent && (
          <div className="contents">
            <dt className="text-foreground">{i18nT("Derived from")}</dt>
            <dd className="font-mono text-xs text-muted-foreground">
              {payload.parent_publication_id}
            </dd>
          </div>
        )}
        {hasPin && payload.pinned_version && (
          <>
            <div className="contents">
              <dt className="text-foreground">{i18nT("Version")}</dt>
              <dd className="text-muted-foreground">
                {i18nT("v {value0} {value1} {value2}", {
                  value0: payload.pinned_version.version_number,
                  value1: " ",
                  value2: payload.pinned_version.label
                    ? ` — ${payload.pinned_version.label}`
                    : "",
                })}
              </dd>
            </div>
            <div className="contents">
              <dt className="text-foreground">{i18nT("Captured")}</dt>
              <dd className="text-muted-foreground">
                <ProvenanceCapturedAt
                  capturedAt={payload.pinned_version.captured_at}
                  payload={payload}
                />
              </dd>
            </div>
          </>
        )}
      </dl>
    </section>
  );
}

function ProvenanceCapturedAt({
  capturedAt,
  payload,
}: {
  capturedAt: string;
  payload: SharePayload;
}) {
  const locale = payload.branding?.default_locale ?? "en";
  return <>{new Date(capturedAt).toLocaleString(locale)}</>;
}

function FooterMeta({
  payload,
  locale,
}: {
  payload: SharePayload;
  locale: string;
}) {
  const items: string[] = [];
  if (payload.created_at) {
    items.push(
      `Published ${new Date(payload.created_at).toLocaleDateString(locale)}`,
    );
  }
  if (payload.expires_at) {
    items.push(
      `Access expires ${new Date(payload.expires_at).toLocaleDateString(locale)}`,
    );
  }
  if (items.length === 0) return null;
  return (
    <div className="mt-6 text-xs text-muted-foreground">
      {items.join(" · ")}
    </div>
  );
}
