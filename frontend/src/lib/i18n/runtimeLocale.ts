import { normalizeLocale } from "./locale";

interface RuntimeLocaleInput {
  authenticated: boolean;
  userLocaleLoaded: boolean;
  userLocale: string | null;
  localLocale: string | null;
  brandingDefaultLocale: string | null;
  browserLocale: string | null;
}

/** Resolve the visible application locale without dropping an explicit local
 * selection while the authenticated preference is loading or unset. */
export function resolveRuntimeLocale({
  authenticated,
  userLocaleLoaded,
  userLocale,
  localLocale,
  brandingDefaultLocale,
  browserLocale,
}: RuntimeLocaleInput): string {
  const authenticatedLocale =
    authenticated && userLocaleLoaded ? userLocale : null;
  return normalizeLocale(
    authenticatedLocale ??
      localLocale ??
      brandingDefaultLocale ??
      browserLocale,
  );
}
