import { useCallback, useState } from "react";
import type { PublicAppPublication, PublishTheme } from "./appPublication";
import {
  captureAppTheme,
  currentAppTone,
  viewerChosenAppTheme,
  type ThemeMode,
} from "./appTheme";

/** The look a publisher chooses for the next publish, starting from the live one. */
export interface PublishedAppLook {
  /** Keep the publisher's current colors, pinned to the mode they see now. */
  pinned: boolean;
  setPinned: (pinned: boolean) => void;
  /** What viewers who have not switched see first, for a viewer-chosen theme. */
  defaultAppearance: ThemeMode;
  setDefaultAppearance: (next: ThemeMode) => void;
  /** The brand logo as an inline `data:` image, or null for none. */
  logo: string | null;
  setLogo: (logo: string | null) => void;
  /** Whether the choices differ from the live publication. */
  changed: boolean;
  /** The theme the next publish sends. */
  theme: () => PublishTheme;
  /** Follow the live publication again, after a publish or revoke. */
  reset: () => void;
}

export function usePublishedAppLook(
  publication: PublicAppPublication | null | undefined,
  colorScheme: "light" | "dark",
): PublishedAppLook {
  // Each choice is unset while it follows the live publication; a new
  // publication lets viewers choose, follows their device and has no logo.
  // A logo choice of null means "no logo", so unset is undefined.
  const [pinChoice, setPinChoice] = useState<boolean | null>(null);
  const [defaultChoice, setDefaultChoice] = useState<ThemeMode | null>(null);
  const [logoChoice, setLogoChoice] = useState<string | null | undefined>(undefined);

  const publishedPinned = Boolean(publication && publication.theme_mode !== "system");
  const publishedDefault: ThemeMode = publication?.default_appearance ?? "system";
  const publishedLogo = publication?.logo ?? null;
  const pinned = pinChoice ?? publishedPinned;
  const defaultAppearance = defaultChoice ?? publishedDefault;
  const logo = logoChoice !== undefined ? logoChoice : publishedLogo;

  const theme = useCallback((): PublishTheme => {
    const look = pinned
      ? captureAppTheme(colorScheme)
      : viewerChosenAppTheme(currentAppTone(), defaultAppearance);
    return logo ? { ...look, logo } : look;
  }, [colorScheme, defaultAppearance, logo, pinned]);
  const reset = useCallback(() => {
    setPinChoice(null);
    setDefaultChoice(null);
    setLogoChoice(undefined);
  }, []);

  return {
    pinned,
    setPinned: setPinChoice,
    defaultAppearance,
    setDefaultAppearance: setDefaultChoice,
    logo,
    setLogo: setLogoChoice,
    changed:
      pinned !== publishedPinned ||
      (!pinned && defaultAppearance !== publishedDefault) ||
      logo !== publishedLogo,
    theme,
    reset,
  };
}
