import { apiFetch } from "@/api/client";

export interface LocaleMetadata {
  code: string;
  native_name: string;
  english_name: string;
  rtl: boolean;
}

export interface LocalePreference {
  locale_preference: string | null;
}

/** Keeps pre-auth locale selection usable when the public catalog is offline. */
export const FALLBACK_LOCALES: readonly LocaleMetadata[] = [
  { code: "en", native_name: "English", english_name: "English", rtl: false },
  { code: "es", native_name: "Español", english_name: "Spanish", rtl: false },
  {
    code: "pt-BR",
    native_name: "Português (Brasil)",
    english_name: "Portuguese (Brazil)",
    rtl: false,
  },
  { code: "fr", native_name: "Français", english_name: "French", rtl: false },
  { code: "ru", native_name: "Русский", english_name: "Russian", rtl: false },
  {
    code: "zh-CN",
    native_name: "简体中文",
    english_name: "Chinese (Simplified)",
    rtl: false,
  },
  {
    code: "zh-TW",
    native_name: "繁體中文",
    english_name: "Chinese (Traditional)",
    rtl: false,
  },
];

export function listLocales(): Promise<LocaleMetadata[]> {
  return apiFetch<LocaleMetadata[]>("/i18n/locales");
}

export function getMyLocale(): Promise<LocalePreference> {
  return apiFetch<LocalePreference>("/users/me/locale");
}

export function setMyLocale(
  localePreference: string | null,
): Promise<LocalePreference> {
  return apiFetch<LocalePreference>("/users/me/locale", {
    method: "PATCH",
    body: JSON.stringify({ locale_preference: localePreference }),
  });
}
