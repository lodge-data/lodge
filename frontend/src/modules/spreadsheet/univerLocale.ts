import { normalizeLocale } from "@/lib/i18n";
import { isPlainObject } from "./spreadsheetPrimitiveUtils";

export type UniverLocaleCode =
  | "enUS"
  | "esES"
  | "frFR"
  | "ruRU"
  | "zhCN"
  | "zhTW";

type LocaleMessages = Record<string, unknown>;

export interface UniverLocaleBundle {
  code: UniverLocaleCode;
  messages: LocaleMessages;
}

async function presetMessages(
  locale: string,
): Promise<{ code: UniverLocaleCode; messages: LocaleMessages }> {
  switch (normalizeLocale(locale)) {
    case "es":
      return {
        code: "esES",
        messages: (await import("@univerjs/preset-sheets-core/locales/es-ES"))
          .default,
      };
    case "fr":
      return {
        code: "frFR",
        messages: (await import("@univerjs/preset-sheets-core/locales/fr-FR"))
          .default,
      };
    case "ru":
      return {
        code: "ruRU",
        messages: (await import("@univerjs/preset-sheets-core/locales/ru-RU"))
          .default,
      };
    case "zh-CN":
      return {
        code: "zhCN",
        messages: (await import("@univerjs/preset-sheets-core/locales/zh-CN"))
          .default,
      };
    case "zh-TW":
      return {
        code: "zhTW",
        messages: (await import("@univerjs/preset-sheets-core/locales/zh-TW"))
          .default,
      };
    default:
      return {
        code: "enUS",
        messages: (await import("@univerjs/preset-sheets-core/locales/en-US"))
          .default,
      };
  }
}

function namespace(messages: LocaleMessages, name: string): LocaleMessages {
  const value = messages[name];
  return isPlainObject(value) ? value : {};
}

/**
 * The "number stored as text" cell alert reads its title and message from
 * `sheets-ui.info`, but Univer (through 0.25.x) ships those strings under
 * `sheets-numfmt-ui.info`, so the alert showed its raw keys. Give `sheets-ui`
 * the same strings, in every language Univer translates them into. Delete this
 * once Univer ships them under `sheets-ui`.
 */
export function withCellAlertText(messages: LocaleMessages): LocaleMessages {
  const sheetsUi = namespace(messages, "sheets-ui");
  return {
    ...messages,
    "sheets-ui": {
      ...sheetsUi,
      info: {
        ...namespace(namespace(messages, "sheets-numfmt-ui"), "info"),
        ...namespace(sheetsUi, "info"),
      },
    },
  };
}

/** Load only the Univer language pack needed by the active Lodge locale. */
export async function loadUniverLocale(
  locale: string,
): Promise<UniverLocaleBundle> {
  const { code, messages } = await presetMessages(locale);
  return { code, messages: withCellAlertText(messages) };
}
