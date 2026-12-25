import { type ReactNode, useEffect, useMemo, useRef, useState } from "react";
import {
  getMyLocale,
  listLocales,
  setMyLocale,
  FALLBACK_LOCALES,
  type LocaleMetadata,
} from "@/api/locale";
import { subscribeAuthBoundary } from "@/lib/authBoundary";

import {
  canonicalLocaleFilename,
  loadCatalog,
  normalizeLocale,
  setActiveLocale,
  setSourceTextTranslator,
  translateMessage,
  translateRichMessage,
} from "@/lib/i18n";
import { resolveRuntimeLocale } from "@/lib/i18n/runtimeLocale";
import type { MessageCatalog } from "@/lib/i18n";
import {
  formatBytes,
  formatCompactNumber,
  formatDateTime,
  formatDateTimeInZone,
  formatDuration,
  formatNumber,
  formatPercent,
  formatRelativeTime,
  getUserTimeZone,
} from "@/lib/i18n/format";
import {
  I18nContext,
  setStandaloneI18n,
  type I18nContextValue,
} from "@/lib/i18n/context";
import { setApiErrorTranslator } from "@/api/response";
import { LatestRequestGate } from "@/lib/i18n/latestRequestGate";

const LOCALE_STORAGE_KEY = "lodge.locale";
const PENDING_LOCALE_STORAGE_KEY = "lodge.pending-locale";
const BRANDING_DEFAULT_LOCALE_EVENT = "lodge:branding-default-locale";

function readStoredLocale(): string | null {
  try {
    return window.localStorage.getItem(LOCALE_STORAGE_KEY);
  } catch {
    return null;
  }
}

function writeStoredLocale(locale: string | null): void {
  try {
    if (locale) window.localStorage.setItem(LOCALE_STORAGE_KEY, locale);
    else window.localStorage.removeItem(LOCALE_STORAGE_KEY);
  } catch {
    // Locale persistence is best-effort; private browsing can block storage.
  }
}

function readPendingLocale(): string | null {
  try {
    return window.localStorage.getItem(PENDING_LOCALE_STORAGE_KEY);
  } catch {
    return null;
  }
}

function writePendingLocale(locale: string | null): void {
  try {
    if (locale) window.localStorage.setItem(PENDING_LOCALE_STORAGE_KEY, locale);
    else window.localStorage.removeItem(PENDING_LOCALE_STORAGE_KEY);
  } catch {
    // The current page still changes language when storage is unavailable.
  }
}

export function I18nProvider({ children }: { children: ReactNode }) {
  const [anonymousLocale, setAnonymousLocaleState] = useState<string | null>(
    () => (typeof window === "undefined" ? null : readStoredLocale()),
  );
  const [authenticated, setAuthenticated] = useState(false);
  const [userLocaleLoaded, setUserLocaleLoaded] = useState(false);
  const [userLocale, setUserLocale] = useState<string | null>(null);
  const [availableLocales, setAvailableLocales] = useState<LocaleMetadata[]>(
    () => [...FALLBACK_LOCALES],
  );
  const [loadedCatalog, setLoadedCatalog] = useState<{
    locale: string;
    messages: MessageCatalog;
  }>({ locale: "en", messages: {} });
  const [brandingDefaultLocale, setBrandingDefaultLocale] = useState<
    string | null
  >(null);
  const preferenceRequests = useRef(new LatestRequestGate());

  const locale = resolveRuntimeLocale({
    authenticated,
    userLocaleLoaded,
    userLocale,
    localLocale: anonymousLocale,
    brandingDefaultLocale,
    browserLocale: typeof navigator === "undefined" ? null : navigator.language,
  });
  setActiveLocale(locale);

  useEffect(() => {
    let active = true;
    void listLocales()
      .then((locales) => {
        if (active) setAvailableLocales(locales);
      })
      .catch((error: unknown) => {
        console.error("Failed to load the locale catalog", error);
        if (active) setAvailableLocales([...FALLBACK_LOCALES]);
      });
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    const requests = preferenceRequests.current;
    const handleAuthBoundary = (isAuthenticated: boolean) => {
      setAuthenticated(isAuthenticated);
      setUserLocaleLoaded(!isAuthenticated);
      setUserLocale(null);
      if (!isAuthenticated) {
        requests.invalidate();
        return;
      }

      const pendingLocale = readPendingLocale();
      if (pendingLocale) {
        const normalized = normalizeLocale(pendingLocale);
        setUserLocale(normalized);
        setUserLocaleLoaded(true);
        setAnonymousLocaleState(normalized);
        writeStoredLocale(normalized);
        void requests
          .run(
            () => setMyLocale(normalized),
            (preference) => {
              setUserLocale(preference.locale_preference);
              setAnonymousLocaleState(preference.locale_preference);
              writeStoredLocale(preference.locale_preference);
              writePendingLocale(null);
            },
            (error) => {
              console.error(
                "Failed to save the selected locale after sign-in",
                error,
              );
            },
          )
          .catch(() => undefined);
        return;
      }

      void requests
        .run(
          getMyLocale,
          (preference) => {
            setUserLocale(preference.locale_preference);
            setUserLocaleLoaded(true);
          },
          (error) => {
            console.error("Failed to load the user's locale preference", error);
            setUserLocaleLoaded(true);
          },
        )
        .catch(() => undefined);
    };
    const unsubscribe = subscribeAuthBoundary(handleAuthBoundary);
    return () => {
      requests.invalidate();
      unsubscribe();
    };
  }, []);

  useEffect(() => {
    const handleBrandingDefaultLocale = (event: Event) => {
      const locale =
        event instanceof CustomEvent && typeof event.detail === "string"
          ? event.detail
          : null;
      if (
        !(authenticated && userLocaleLoaded && userLocale) &&
        !anonymousLocale
      ) {
        setBrandingDefaultLocale(locale);
      }
    };
    window.addEventListener(
      BRANDING_DEFAULT_LOCALE_EVENT,
      handleBrandingDefaultLocale,
    );
    return () =>
      window.removeEventListener(
        BRANDING_DEFAULT_LOCALE_EVENT,
        handleBrandingDefaultLocale,
      );
  }, [anonymousLocale, authenticated, userLocale, userLocaleLoaded]);

  useEffect(() => {
    document.documentElement.lang = locale;
    const metadata = availableLocales.find((entry) => entry.code === locale);
    document.documentElement.dir = metadata?.rtl ? "rtl" : "ltr";
  }, [availableLocales, locale]);

  useEffect(() => {
    let active = true;
    const catalogLocale = canonicalLocaleFilename(locale);
    if (catalogLocale === "en") {
      setLoadedCatalog({ locale: "en", messages: {} });
      return () => {
        active = false;
      };
    }
    void loadCatalog(catalogLocale)
      .then((messages) => {
        if (active) setLoadedCatalog({ locale: catalogLocale, messages });
      })
      .catch((error: unknown) => {
        console.error(
          `Failed to load the ${catalogLocale} message catalog`,
          error,
        );
        if (active) setLoadedCatalog({ locale: catalogLocale, messages: {} });
      });
    return () => {
      active = false;
    };
  }, [locale]);

  const value = useMemo<I18nContextValue>(() => {
    const catalog =
      loadedCatalog.locale === locale ? loadedCatalog.messages : {};
    return {
      locale,
      localePreference: userLocale,
      availableLocales,
      userTimeZone: getUserTimeZone(),
      setLocale: async (nextLocale) => {
        const normalized = nextLocale ? normalizeLocale(nextLocale) : null;
        const previousAnonymousLocale = anonymousLocale;
        const previousAuthenticated = authenticated;
        const previousUserLocaleLoaded = userLocaleLoaded;
        const previousUserLocale = userLocale;
        setAuthenticated(true);
        setUserLocaleLoaded(true);
        setUserLocale(normalized);
        setAnonymousLocaleState(normalized);
        writeStoredLocale(normalized);
        writePendingLocale(normalized);
        await preferenceRequests.current.run(
          () => setMyLocale(normalized),
          (preference) => {
            setUserLocale(preference.locale_preference);
            setAnonymousLocaleState(preference.locale_preference);
            writeStoredLocale(preference.locale_preference);
            writePendingLocale(null);
          },
          () => {
            setAuthenticated(previousAuthenticated);
            setUserLocaleLoaded(previousUserLocaleLoaded);
            setUserLocale(previousUserLocale);
            setAnonymousLocaleState(previousAnonymousLocale);
            writeStoredLocale(previousAnonymousLocale);
          },
        );
      },
      setAnonymousLocale: (nextLocale) => {
        const normalized = normalizeLocale(nextLocale);
        setAnonymousLocaleState(normalized);
        writeStoredLocale(normalized);
        writePendingLocale(normalized);
      },
      t: (descriptor, values) => {
        const id = typeof descriptor === "string" ? descriptor : descriptor.id;
        const defaultMessage =
          typeof descriptor === "string"
            ? descriptor
            : descriptor.defaultMessage;
        return translateMessage(
          catalog,
          {},
          id,
          defaultMessage,
          typeof descriptor === "string"
            ? values
            : { ...descriptor.values, ...values },
          locale,
        );
      },
      rich: (descriptor, values) => {
        const id = typeof descriptor === "string" ? descriptor : descriptor.id;
        const defaultMessage =
          typeof descriptor === "string"
            ? descriptor
            : descriptor.defaultMessage;
        return translateRichMessage(
          catalog,
          {},
          id,
          defaultMessage,
          typeof descriptor === "string"
            ? values
            : { ...descriptor.values, ...values },
          locale,
        );
      },
      formatDateTime: (input, options) =>
        formatDateTime(input, locale, options),
      formatDateTimeInZone: (input, timeZone, options) =>
        formatDateTimeInZone(input, locale, timeZone, options),
      formatNumber: (input, options) => formatNumber(input, locale, options),
      formatBytes: (input, options) => formatBytes(input, locale, options),
      formatRelativeTime: (input, options) =>
        formatRelativeTime(input, locale, options),
      formatPercent: (input, options) => formatPercent(input, locale, options),
      formatCompactNumber: (input, options) =>
        formatCompactNumber(input, locale, options),
      formatDuration: (input, options) =>
        formatDuration(input, locale, options),
    };
  }, [
    anonymousLocale,
    authenticated,
    availableLocales,
    loadedCatalog,
    locale,
    userLocale,
    userLocaleLoaded,
  ]);

  setApiErrorTranslator((message) => value.t(message));

  const catalogReady =
    canonicalLocaleFilename(locale) === "en" || loadedCatalog.locale === locale;

  // Pure model helpers preserve their historical string contracts while using
  // the same active catalog as React presentation code.
  setSourceTextTranslator(value.t);

  useEffect(() => {
    setStandaloneI18n(value);
    return () => setStandaloneI18n(null);
  }, [value]);

  useEffect(
    () => () => {
      setSourceTextTranslator(null);
      setApiErrorTranslator(null);
    },
    [],
  );

  return (
    <I18nContext.Provider value={value}>
      {catalogReady ? children : null}
    </I18nContext.Provider>
  );
}
