import type React from "react";
import { hexToOklchString, primaryForeground } from "@/hooks/useBranding";
import { useI18n } from "@/lib/i18n";

interface BrandingForm {
  display_name: string | null;
  logo_url: string | null;
  logo_content_type: string | null;
  primary_color: string | null;
  accent_color: string | null;
  background_color: string | null;
  foreground_color: string | null;
  card_color: string | null;
  muted_color: string | null;
  border_color: string | null;
  destructive_color: string | null;
}

// Light theme defaults from index.css
const D = {
  primary: "oklch(0.205 0.014 285.823)",
  primaryFg: "oklch(0.985 0.002 247.858)",
  accent: "oklch(0.968 0.003 264.542)",
  accentFg: "oklch(0.205 0.014 285.823)",
  background: "oklch(0.985 0.002 247.858)",
  foreground: "oklch(0.145 0.014 285.823)",
  card: "oklch(0.985 0.002 247.858)",
  muted: "oklch(0.967 0.003 264.542)",
  mutedFg: "oklch(0.556 0.012 264.531)",
  border: "oklch(0.928 0.006 264.531)",
  destructive: "oklch(0.577 0.245 27.325)",
  destructiveFg: "oklch(0.985 0.002 247.858)",
};

function ok(hex: string | null | undefined): string | null {
  if (!hex) return null;
  return hexToOklchString(hex);
}

export function BrandingPreview({
  form,
  logoSrc,
}: {
  form: BrandingForm;
  logoSrc?: string | null;
}) {
  const { t: i18nT } = useI18n();
  const primary = ok(form.primary_color) ?? D.primary;
  const primaryFg = form.primary_color
    ? primaryForeground(form.primary_color)
    : D.primaryFg;
  const accent = ok(form.accent_color) ?? D.accent;
  const accentFg = form.accent_color
    ? primaryForeground(form.accent_color)
    : D.accentFg;
  const bg = ok(form.background_color) ?? D.background;
  const fg = ok(form.foreground_color) ?? D.foreground;
  const card = ok(form.card_color) ?? D.card;
  const muted = ok(form.muted_color) ?? D.muted;
  const border = ok(form.border_color) ?? D.border;
  const destructive = ok(form.destructive_color) ?? D.destructive;
  const destructiveFg = form.destructive_color
    ? primaryForeground(form.destructive_color)
    : D.destructiveFg;

  const vars = {
    "--primary": primary,
    "--primary-foreground": primaryFg,
    "--accent": accent,
    "--accent-foreground": accentFg,
    "--background": bg,
    "--foreground": fg,
    "--card": card,
    "--card-foreground": fg,
    "--muted": muted,
    "--muted-foreground": D.mutedFg,
    "--border": border,
    "--input": border,
    "--destructive": destructive,
    "--destructive-foreground": destructiveFg,
    "--ring": primary,
  } as React.CSSProperties;

  const resolvedLogoSrc = logoSrc ?? null;

  return (
    <div
      className="overflow-hidden rounded-xl border"
      style={{ ...vars, borderColor: border }}
    >
      {/* Mock nav */}
      <div
        className="flex items-center gap-3 px-4 py-3"
        style={{ background: card, borderBottom: `1px solid ${border}` }}
      >
        {resolvedLogoSrc ? (
          <img
            src={resolvedLogoSrc}
            alt={i18nT("logo")}
            className="h-6 w-auto object-contain"
          />
        ) : (
          <div className="h-6 w-6 rounded" style={{ background: primary }} />
        )}
        <span className="text-sm font-semibold" style={{ color: fg }}>
          {form.display_name || i18nT("Your App")}
        </span>
        <div className="ml-auto flex items-center gap-4">
          {[i18nT("Home"), i18nT("Data"), i18nT("Reports")].map((item) => (
            <span
              key={item}
              className="text-xs"
              style={{ color: `oklch(from ${fg} l c h / 0.6)` }}
            >
              {item}
            </span>
          ))}
        </div>
      </div>

      {/* Content area */}
      <div className="p-4 space-y-4" style={{ background: bg }}>
        {/* Buttons row */}
        <div className="flex flex-wrap gap-2">
          <button
            className="px-3 py-1.5 rounded text-xs font-medium"
            style={{ background: primary, color: primaryFg }}
          >
            {i18nT("Primary")}
          </button>
          <button
            className="px-3 py-1.5 rounded text-xs font-medium"
            style={{
              background: "transparent",
              border: `1px solid ${border}`,
              color: fg,
            }}
          >
            {i18nT("Outline")}
          </button>
          <button
            className="px-3 py-1.5 rounded text-xs font-medium"
            style={{ background: muted, color: D.mutedFg }}
          >
            {i18nT("Secondary")}
          </button>
          <button
            className="px-3 py-1.5 rounded text-xs font-medium"
            style={{ background: destructive, color: destructiveFg }}
          >
            {i18nT("Danger")}
          </button>
        </div>

        {/* Card */}
        <div
          className="rounded-lg p-4"
          style={{ background: card, border: `1px solid ${border}` }}
        >
          <div className="text-sm font-semibold mb-1" style={{ color: fg }}>
            {i18nT("Research Project")}
          </div>
          <div className="text-xs mb-3" style={{ color: D.mutedFg }}>
            {i18nT("12 documents · 3 collaborators · Updated 2h ago")}
          </div>
          <div className="flex gap-2">
            <span
              className="text-xs px-2 py-0.5 rounded-full"
              style={{ background: accent, color: accentFg }}
            >
              {i18nT("Active")}
            </span>
            <span
              className="text-xs px-2 py-0.5 rounded-full"
              style={{
                background: `oklch(from ${primary} l c h / 0.12)`,
                color: primary,
              }}
            >
              {i18nT("IRB Approved")}
            </span>
          </div>
        </div>

        {/* Input */}
        <div
          className="rounded-lg px-3 py-2 flex items-center gap-2 text-xs"
          style={{
            background: card,
            border: `1px solid ${border}`,
            color: D.mutedFg,
          }}
        >
          <svg
            width="12"
            height="12"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
          >
            <circle cx="11" cy="11" r="8" />
            <path d="m21 21-4.35-4.35" />
          </svg>
          {i18nT("Search documents, entities, projects…")}
          <span
            className="ml-auto text-xs px-1.5 py-0.5 rounded"
            style={{ background: muted, color: D.mutedFg }}
          >
            {i18nT("⌘K")}
          </span>
        </div>

        {/* Color swatches */}
        <div>
          <div className="text-xs mb-1.5" style={{ color: D.mutedFg }}>
            {i18nT("Theme tokens")}
          </div>
          <div className="flex gap-1.5 flex-wrap">
            {[
              { label: i18nT("Primary"), color: primary },
              { label: i18nT("Accent"), color: accent },
              { label: i18nT("Card"), color: card },
              { label: i18nT("Muted"), color: muted },
              { label: i18nT("Border"), color: border },
              { label: i18nT("Danger"), color: destructive },
            ].map(({ label, color }) => (
              <div key={label} className="flex flex-col items-center gap-1">
                <div
                  className="w-8 h-8 rounded"
                  style={{ background: color, border: `1px solid ${border}` }}
                  title={label}
                />
                <span
                  className="text-xs"
                  style={{ color: D.mutedFg, fontSize: "9px" }}
                >
                  {label}
                </span>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
