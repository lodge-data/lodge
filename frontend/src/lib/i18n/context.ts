import {
  createContext,
  useContext,
  useSyncExternalStore,
  type ReactNode,
} from "react";

import type {
  MessageDescriptor,
  MessageValues,
  RichMessageValues,
} from "./catalog";
import type { LocaleMetadata } from "@/api/locale";
import type {
  CompactNumberOptions,
  DateTimeOptions,
  DurationOptions,
  NumberOptions,
  PercentOptions,
  RelativeTimeOptions,
  FallbackOption,
} from "./format";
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
} from "./format";
import { translateMessage, translateRichMessage } from "./catalog";

export interface I18nContextValue {
  locale: string;
  localePreference: string | null;
  availableLocales: LocaleMetadata[];
  userTimeZone: string;
  setLocale: (locale: string | null) => Promise<void>;
  setAnonymousLocale: (locale: string) => void;
  t: (descriptor: MessageDescriptor | string, values?: MessageValues) => string;
  rich: (
    descriptor: MessageDescriptor | string,
    values?: RichMessageValues,
  ) => ReactNode;
  formatDateTime: (
    value: string | number | Date | null | undefined,
    options?: DateTimeOptions,
  ) => string;
  formatDateTimeInZone: (
    value: string | number | Date | null | undefined,
    timeZone: string,
    options?: DateTimeOptions,
  ) => string;
  formatNumber: (
    value: number | null | undefined,
    options?: NumberOptions,
  ) => string;
  formatBytes: (
    bytes: number | null | undefined,
    options?: FallbackOption,
  ) => string;
  formatRelativeTime: (
    value: string | number | Date | null | undefined,
    options?: RelativeTimeOptions,
  ) => string;
  formatPercent: (
    value: number | null | undefined,
    options?: PercentOptions,
  ) => string;
  formatCompactNumber: (
    value: number | null | undefined,
    options?: CompactNumberOptions,
  ) => string;
  formatDuration: (
    seconds: number | null | undefined,
    options?: DurationOptions,
  ) => string;
}

const STANDALONE_LOCALE = "en";

/**
 * English fallback for isolated component renders such as tests, stories, and
 * embedders that have not mounted the application provider. The application
 * provider replaces every value below during normal runtime.
 */
const englishStandaloneI18n: I18nContextValue = {
  locale: STANDALONE_LOCALE,
  localePreference: null,
  availableLocales: [],
  userTimeZone: getUserTimeZone() || "UTC",
  setLocale: async () => undefined,
  setAnonymousLocale: () => undefined,
  t: (descriptor, values) => {
    const message =
      typeof descriptor === "string"
        ? { id: descriptor, defaultMessage: descriptor }
        : descriptor;
    return translateMessage(
      {},
      {},
      message.id,
      message.defaultMessage,
      { ...message.values, ...values },
      STANDALONE_LOCALE,
    );
  },
  rich: (descriptor, values) => {
    const message =
      typeof descriptor === "string"
        ? { id: descriptor, defaultMessage: descriptor }
        : descriptor;
    return translateRichMessage(
      {},
      {},
      message.id,
      message.defaultMessage,
      { ...message.values, ...values },
      STANDALONE_LOCALE,
    );
  },
  formatDateTime: (value, options) =>
    formatDateTime(value, STANDALONE_LOCALE, options),
  formatDateTimeInZone: (value, timeZone, options) =>
    formatDateTimeInZone(value, STANDALONE_LOCALE, timeZone, options),
  formatNumber: (value, options) =>
    formatNumber(value, STANDALONE_LOCALE, options),
  formatBytes: (value, options) =>
    formatBytes(value, STANDALONE_LOCALE, options),
  formatRelativeTime: (value, options) =>
    formatRelativeTime(value, STANDALONE_LOCALE, options),
  formatPercent: (value, options) =>
    formatPercent(value, STANDALONE_LOCALE, options),
  formatCompactNumber: (value, options) =>
    formatCompactNumber(value, STANDALONE_LOCALE, options),
  formatDuration: (value, options) =>
    formatDuration(value, STANDALONE_LOCALE, options),
};

let activeStandaloneI18n = englishStandaloneI18n;
const standaloneListeners = new Set<() => void>();

function subscribeToStandaloneI18n(listener: () => void): () => void {
  standaloneListeners.add(listener);
  return () => standaloneListeners.delete(listener);
}

function getStandaloneI18n(): I18nContextValue {
  return activeStandaloneI18n;
}

function subscribeToNothing(): () => void {
  return () => undefined;
}

/**
 * Keep React trees mounted outside the application's primary root in lockstep
 * with the active provider. Lodge embeds and independently mounted workspaces
 * must not silently fall back to English when the rest of the shell changes
 * locale.
 */
export function setStandaloneI18n(value: I18nContextValue | null): void {
  const nextValue = value ?? englishStandaloneI18n;
  if (activeStandaloneI18n === nextValue) return;
  activeStandaloneI18n = nextValue;
  standaloneListeners.forEach((listener) => listener());
}

export const I18nContext = createContext<I18nContextValue | null>(null);

export function useI18n(): I18nContextValue {
  const context = useContext(I18nContext);
  const standalone = useSyncExternalStore(
    context ? subscribeToNothing : subscribeToStandaloneI18n,
    getStandaloneI18n,
    getStandaloneI18n,
  );
  return context ?? standalone;
}
