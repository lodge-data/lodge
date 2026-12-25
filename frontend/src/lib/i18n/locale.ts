export const DEFAULT_LOCALE = "en";

let activeLocale = DEFAULT_LOCALE;

/** Canonical filename form for every bundled catalog
 * (``"pt-BR"``, not ``"pt-br"``). Source of truth: the keys of
 * ``CATALOGS``. Mirror this set in
 * ``backend/modules/tenants/locales.py::SUPPORTED_LOCALES``. */
export const SUPPORTED_LOCALE_FILENAMES = [
  "en",
  "es",
  "pt-BR",
  "fr",
  "ru",
  "zh-CN",
  "zh-TW",
] as const;

const SUPPORTED_LOCALES = new Map(
  SUPPORTED_LOCALE_FILENAMES.map((filename) => [
    filename.toLowerCase(),
    filename,
  ]),
);

const LOCALE_ALIASES: Readonly<Record<string, string>> = {
  zh: "zh-CN",
  "zh-hans": "zh-CN",
  "zh-hans-cn": "zh-CN",
  "zh-sg": "zh-CN",
  "zh-hant": "zh-TW",
  "zh-hant-hk": "zh-TW",
  "zh-hant-tw": "zh-TW",
  "zh-hk": "zh-TW",
  "zh-mo": "zh-TW",
};

export function normalizeLocale(value: string | null | undefined): string {
  if (!value) return DEFAULT_LOCALE;
  const normalized = value.trim().replace("_", "-").toLowerCase();
  if (!normalized) return DEFAULT_LOCALE;
  const exact = SUPPORTED_LOCALES.get(normalized);
  if (exact) return exact;
  const alias = LOCALE_ALIASES[normalized];
  if (alias) return alias;
  const base = normalized.split("-")[0];
  return SUPPORTED_LOCALES.get(base) ?? LOCALE_ALIASES[base] ?? DEFAULT_LOCALE;
}

export function isSupportedLocale(value: string): boolean {
  const normalized = value.trim().replaceAll("_", "-").toLowerCase();
  if (!normalized) return false;
  return SUPPORTED_LOCALES.has(normalized) || normalized in LOCALE_ALIASES;
}

export function canonicalLocaleFilename(locale: string): string {
  return normalizeLocale(locale);
}

export function setActiveLocale(locale: string): void {
  activeLocale = normalizeLocale(locale);
}

export function getActiveLocale(): string {
  return activeLocale;
}
