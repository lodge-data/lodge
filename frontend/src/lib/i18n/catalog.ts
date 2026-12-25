import IntlMessageFormat from "intl-messageformat";
import type { ReactNode } from "react";

export type MessageValues = Record<
  string,
  string | number | boolean | null | undefined
>;
export type RichMessageValues = Record<
  string,
  | string
  | number
  | boolean
  | null
  | undefined
  | ((chunks: ReactNode[]) => ReactNode)
>;

export type MessageCatalog = Record<string, string>;

export interface MessageDescriptor {
  id: string;
  defaultMessage: string;
  values?: MessageValues;
}

export type LocalizedText = string | MessageDescriptor;

export function defineMessage(
  id: string,
  defaultMessage: string,
): MessageDescriptor {
  return { id, defaultMessage };
}

export function defineText(
  defaultMessage: string,
  values?: MessageValues,
): LocalizedText {
  return { id: defaultMessage, defaultMessage, values };
}

export function sourceText(text: LocalizedText): string {
  return typeof text === "string"
    ? text
    : interpolateMessage(text.defaultMessage, text.values, "en");
}

/** Resolve static message metadata with the provider's current locale. */
export function localizeText(text: LocalizedText): string {
  if (typeof text === "string") return text;
  return sourceTextTranslator?.(text, text.values) ?? sourceText(text);
}

let sourceTextTranslator:
  | ((descriptor: MessageDescriptor, values?: MessageValues) => string)
  | null = null;

export function setSourceTextTranslator(
  translator:
    | ((descriptor: MessageDescriptor, values?: MessageValues) => string)
    | null,
): void {
  sourceTextTranslator = translator;
}

/**
 * Register a translatable source message while preserving a string-returning
 * API. The active provider translates it; standalone callers receive the
 * English source string.
 */
export function defineSourceText(
  defaultMessage: string,
  values?: MessageValues,
): string {
  const descriptor = defineText(defaultMessage, values) as MessageDescriptor;
  return sourceTextTranslator?.(descriptor) ?? sourceText(descriptor);
}

const formatterCache = new Map<string, IntlMessageFormat>();

function formatter(message: string, locale: string): IntlMessageFormat | null {
  const key = `${locale}\u0000${message}`;
  const cached = formatterCache.get(key);
  if (cached) return cached;
  try {
    const compiled = new IntlMessageFormat(message, locale);
    formatterCache.set(key, compiled);
    return compiled;
  } catch (error) {
    // Dynamic runtime text (backend error messages, user-authored names)
    // flows through the translator as a template; a brace the ICU parser
    // rejects must render verbatim, never crash the render tree. Rejected
    // messages stay out of the cache — they are keyed by unbounded runtime
    // text, and re-parsing a bad string is cheaper than retaining it.
    if (import.meta.env.DEV) {
      console.warn("i18n: ICU parse failed; rendering verbatim", {
        message,
        error,
      });
    }
    return null;
  }
}

const PLACEHOLDER_PATTERN = /\{([A-Za-z0-9_.-]+)\}/g;

/** Pre-ICU interpolation: fill ``{name}`` placeholders that have values and
 * leave everything else verbatim. The fallback for text the ICU formatter
 * cannot handle (malformed template, or placeholders with no value). */
function plainInterpolate(
  message: string,
  values: Record<string, unknown>,
): string {
  return message.replace(PLACEHOLDER_PATTERN, (match, key) => {
    const value = values[key];
    return typeof value === "string" || typeof value === "number"
      ? String(value)
      : match;
  });
}

function normalizeValues<T>(
  values: Record<string, T>,
): Record<string, Exclude<T, boolean | null | undefined> | string> {
  return Object.fromEntries(
    Object.entries(values).map(([key, value]) => [
      key,
      typeof value === "boolean" ? String(value) : (value ?? ""),
    ]),
  ) as Record<string, Exclude<T, boolean | null | undefined> | string>;
}

export function interpolateMessage(
  message: string,
  values: MessageValues = {},
  locale = "en",
): string {
  const normalizedValues = normalizeValues(values);
  const compiled = formatter(message, locale);
  if (compiled) {
    try {
      const output = compiled.format(normalizedValues);
      return Array.isArray(output) ? output.join("") : String(output);
    } catch (error) {
      // A valid ICU template can still fail at format time (a placeholder
      // in dynamic text with no matching value); fall through.
      if (import.meta.env.DEV) {
        console.warn("i18n: ICU format failed; rendering verbatim", {
          message,
          error,
        });
      }
    }
  }
  return plainInterpolate(message, normalizedValues);
}

export function translateMessage(
  catalog: MessageCatalog,
  fallbackCatalog: MessageCatalog,
  id: string,
  defaultMessage: string,
  values?: MessageValues,
  locale = "en",
): string {
  const template = catalog[id] ?? fallbackCatalog[id] ?? defaultMessage;
  return interpolateMessage(template, values, locale);
}

export function translateRichMessage(
  catalog: MessageCatalog,
  fallbackCatalog: MessageCatalog,
  id: string,
  defaultMessage: string,
  values: RichMessageValues = {},
  locale = "en",
): ReactNode {
  const template = catalog[id] ?? fallbackCatalog[id] ?? defaultMessage;
  const normalizedValues = normalizeValues(values);
  const compiled = formatter(template, locale);
  if (compiled) {
    try {
      return compiled.format<ReactNode>(normalizedValues);
    } catch (error) {
      // Fall through to plain interpolation, dropping rich tags. Rich
      // templates in code are static, so this only fires for dynamic text.
      if (import.meta.env.DEV) {
        console.warn("i18n: ICU format failed; rendering verbatim", {
          message: template,
          error,
        });
      }
    }
  }
  return plainInterpolate(template, normalizedValues);
}
