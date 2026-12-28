import { defineText, useI18n } from "@/lib/i18n";
import { useEffect } from "react";

import {
  hexToOklchString,
  primaryForeground,
  useBranding,
} from "@/hooks/useBranding";
import { useTheme } from "@/providers/ThemeProvider";

const BRANDING_DEFAULT_LOCALE_EVENT = "lodge:branding-default-locale";
const DEFAULT_TITLE = defineText("Lodge");
const BRANDING_COLOR_VARS = [
  "--primary",
  "--primary-foreground",
  "--accent",
  "--accent-foreground",
  "--background",
  "--foreground",
  "--card-foreground",
  "--popover-foreground",
  "--card",
  "--popover",
  "--muted",
  "--muted-foreground",
  "--secondary",
  "--secondary-foreground",
  "--border",
  "--input",
  "--ring",
  "--destructive",
  "--destructive-foreground",
  // Sidebar surface family — without these a dark tenant brand leaves the
  // sidebar + row highlights on the light-theme defaults (cream), while the
  // main content is themed. Map them so the whole shell follows the brand.
  "--sidebar",
  "--sidebar-foreground",
  "--sidebar-primary",
  "--sidebar-primary-foreground",
  "--sidebar-accent",
  "--sidebar-accent-foreground",
  "--sidebar-border",
  "--sidebar-ring",
] as const;

function publishBrandingDefaultLocale(locale: string | null): void {
  window.dispatchEvent(
    new CustomEvent(BRANDING_DEFAULT_LOCALE_EVENT, { detail: locale }),
  );
}

export function BrandingEffects() {
  const branding = useBranding();
  const { t: i18nT } = useI18n();
  const { setDefaultTheme } = useTheme();

  useEffect(() => {
    document.title = branding?.display_name || i18nT(DEFAULT_TITLE);
  }, [branding?.display_name, i18nT]);

  useEffect(() => {
    publishBrandingDefaultLocale(branding?.default_locale ?? null);
  }, [branding?.default_locale]);

  useEffect(() => {
    // Null means the branding has not loaded, not that there is no default.
    if (!branding) return;
    const theme = branding.default_theme;
    setDefaultTheme(theme === "light" || theme === "dark" ? theme : null);
  }, [branding, setDefaultTheme]);

  useEffect(() => {
    const root = document.documentElement;
    for (const varName of BRANDING_COLOR_VARS) {
      root.style.removeProperty(varName);
    }
    const set = (
      varName: string,
      hex: string | null | undefined,
      fg?: string,
    ) => {
      if (!hex) return;
      const oklch = hexToOklchString(hex);
      if (!oklch) return;
      root.style.setProperty(varName, oklch);
      if (fg !== undefined) root.style.setProperty(`${varName}-foreground`, fg);
    };
    if (branding?.primary_color) {
      set(
        "--primary",
        branding.primary_color,
        primaryForeground(branding.primary_color),
      );
      set(
        "--sidebar-primary",
        branding.primary_color,
        primaryForeground(branding.primary_color),
      );
    }
    if (branding?.accent_color) {
      set(
        "--accent",
        branding.accent_color,
        primaryForeground(branding.accent_color),
      );
      set("--ring", branding.accent_color);
      set("--sidebar-ring", branding.accent_color);
    }
    if (branding?.background_color)
      set("--background", branding.background_color);
    if (branding?.foreground_color) {
      set("--foreground", branding.foreground_color);
      set("--card-foreground", branding.foreground_color);
      set("--popover-foreground", branding.foreground_color);
      set("--secondary-foreground", branding.foreground_color);
      set("--sidebar-foreground", branding.foreground_color);
      set("--sidebar-accent-foreground", branding.foreground_color);
    }
    // Muted text: no dedicated brand color, so blend foreground toward the
    // background so it reads as dimmed on-brand rather than the default gray.
    if (branding?.foreground_color && branding?.background_color) {
      const fg = hexToOklchString(branding.foreground_color);
      const bg = hexToOklchString(branding.background_color);
      if (fg && bg) {
        root.style.setProperty(
          "--muted-foreground",
          `color-mix(in oklch, ${fg} 62%, ${bg})`,
        );
      }
    }
    if (branding?.card_color) {
      set("--card", branding.card_color);
      set("--popover", branding.card_color);
      set("--sidebar", branding.card_color);
    }
    if (branding?.muted_color) {
      set("--muted", branding.muted_color);
      set("--secondary", branding.muted_color);
      set("--sidebar-accent", branding.muted_color);
    }
    if (branding?.border_color) {
      set("--border", branding.border_color);
      set("--input", branding.border_color);
      set("--sidebar-border", branding.border_color);
    }
    if (branding?.destructive_color)
      set(
        "--destructive",
        branding.destructive_color,
        primaryForeground(branding.destructive_color),
      );
    return () => {
      for (const varName of BRANDING_COLOR_VARS) {
        root.style.removeProperty(varName);
      }
    };
  }, [
    branding?.primary_color,
    branding?.accent_color,
    branding?.background_color,
    branding?.foreground_color,
    branding?.card_color,
    branding?.muted_color,
    branding?.border_color,
    branding?.destructive_color,
  ]);

  return null;
}
