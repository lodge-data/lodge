import type { MessageCatalog } from "./catalog";

const CATALOG_LOADERS: Record<
  string,
  () => Promise<{ default: MessageCatalog }>
> = Object.assign(Object.create(null), {
  en: () => import("@/locales/en.json"),
  es: () => import("@/locales/es.json"),
  "pt-BR": () => import("@/locales/pt-BR.json"),
  fr: () => import("@/locales/fr.json"),
  ru: () => import("@/locales/ru.json"),
  "zh-CN": () => import("@/locales/zh-CN.json"),
  "zh-TW": () => import("@/locales/zh-TW.json"),
});

export async function loadCatalog(locale: string): Promise<MessageCatalog> {
  const loader = CATALOG_LOADERS[locale];
  if (!loader) return {};
  return (await loader()).default;
}
