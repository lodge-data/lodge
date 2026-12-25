import { describe, expect, it } from "vitest";
import IntlMessageFormat from "intl-messageformat";

import {
  DEFAULT_LOCALE,
  SUPPORTED_LOCALE_FILENAMES,
  loadCatalog,
} from "../src/lib/i18n";
import { coreMessages } from "../src/lib/i18n/messages";

/**
 * Catalog-drift regression test.
 *
 * Every ``coreMessages`` descriptor must exist in every bundled
 * catalog with a non-empty value, and every catalog key must
 * back at least one descriptor (orphans = wasted translation
 * work). The English catalog additionally has to match each
 * descriptor's inline ``defaultMessage`` exactly — drift between
 * catalog and inline default produces a silent disagreement
 * between the rendered string in en deployments vs the rendered
 * string in any other locale.
 *
 * ``_meta.*`` keys are reserved for provenance metadata
 * (translation status, last-reviewed timestamps); they are not
 * descriptor-backed and must be exempt from the orphan check.
 */

const META_PREFIX = "_meta.";

const CLDR_PLURAL_CATEGORIES = new Set([
  "zero",
  "one",
  "two",
  "few",
  "many",
  "other",
]);

/** A plural's CLDR category branches are the locale's to choose: Russian
 * needs one/few/many/other where English has one/other. So a plural records
 * its exact (``=N``) selectors, whether it has ``other``, any category the
 * locale does not use, and the union of what its branches contain -- not the
 * English category list. ``one`` stays allowed everywhere by convention. */
function pluralStructure(
  options: Record<string, unknown>,
  locale: string,
  visitInto: (value: unknown, into: string[]) => void,
): string[] {
  const allowed = new Set([
    "one",
    "other",
    ...new Intl.PluralRules(locale).resolvedOptions().pluralCategories,
  ]);
  const structure: string[] = ["option:plural"];
  const branches = new Set<string>();
  for (const [selector, option] of Object.entries(options)) {
    if (!CLDR_PLURAL_CATEGORIES.has(selector)) {
      structure.push(`option:${selector}`);
    } else if (!allowed.has(selector)) {
      structure.push(`plural-category-not-in-${locale}:${selector}`);
    }
    const inner: string[] = [];
    visitInto(option, inner);
    inner.forEach((entry) => branches.add(entry));
  }
  if (!("other" in options)) structure.push("plural-missing-other");
  return [...structure, ...branches];
}

function messageStructure(message: string, locale: string): string[] {
  const structure: string[] = [];
  const visitInto = (value: unknown, into: string[]): void => {
    const saved = structure.splice(0);
    visit(value);
    into.push(...structure.splice(0));
    structure.push(...saved);
  };
  const visit = (value: unknown): void => {
    if (Array.isArray(value)) {
      value.forEach(visit);
      return;
    }
    if (!value || typeof value !== "object") return;
    const node = value as Record<string, unknown>;
    if (
      typeof node.type === "number" &&
      node.type !== 0 &&
      typeof node.value === "string"
    ) {
      structure.push(`${node.type}:${node.value}`);
    }
    if (
      node.options &&
      typeof node.options === "object" &&
      typeof node.pluralType === "string"
    ) {
      structure.push(
        ...pluralStructure(
          node.options as Record<string, unknown>,
          locale,
          visitInto,
        ),
      );
    } else if (node.options && typeof node.options === "object") {
      for (const [selector, option] of Object.entries(node.options)) {
        structure.push(`option:${selector}`);
        visit(option);
      }
    }
    if (node.children) visit(node.children);
  };
  visit(new IntlMessageFormat(message, locale).getAst());
  return structure.sort();
}

describe("i18n catalog", () => {
  it("english catalog matches descriptor defaultMessages exactly", async () => {
    const en = await loadCatalog(DEFAULT_LOCALE);
    const drifted: Array<{ id: string; descriptor: string; locale: string }> =
      [];

    for (const descriptor of Object.values(coreMessages)) {
      const value = en[descriptor.id];
      if (value !== undefined && value !== descriptor.defaultMessage) {
        drifted.push({
          id: descriptor.id,
          descriptor: descriptor.defaultMessage,
          locale: value,
        });
      }
    }

    expect(drifted).toEqual([]);
  });

  it.each(SUPPORTED_LOCALE_FILENAMES)(
    "%s catalog covers every descriptor key",
    async (locale) => {
      const [english, catalog] = await Promise.all([
        loadCatalog(DEFAULT_LOCALE),
        loadCatalog(locale),
      ]);
      const missing = Object.keys(english).filter((id) => !(id in catalog));
      expect(missing).toEqual([]);
    },
  );

  it.each(SUPPORTED_LOCALE_FILENAMES)(
    "%s catalog preserves ICU arguments, tags, and selectors",
    async (locale) => {
      const [english, catalog] = await Promise.all([
        loadCatalog(DEFAULT_LOCALE),
        loadCatalog(locale),
      ]);
      const drifted = Object.keys(english).filter(
        (id) =>
          messageStructure(english[id], DEFAULT_LOCALE).join("|") !==
          messageStructure(catalog[id], locale).join("|"),
      );
      expect(drifted).toEqual([]);
    },
  );

  it.each(SUPPORTED_LOCALE_FILENAMES)(
    "%s catalog contains valid ICU messages",
    async (locale) => {
      const catalog = await loadCatalog(locale);
      const invalid: Array<{ id: string; error: string }> = [];
      for (const [id, message] of Object.entries(catalog)) {
        if (id.startsWith(META_PREFIX)) continue;
        try {
          new IntlMessageFormat(message, locale);
        } catch (error) {
          invalid.push({
            id,
            error: error instanceof Error ? error.message : String(error),
          });
        }
      }
      expect(invalid).toEqual([]);
    },
  );

  it.each(SUPPORTED_LOCALE_FILENAMES)(
    "%s catalog contains no leaked translation sentinels",
    async (locale) => {
      const catalog = await loadCatalog(locale);
      const leaked = Object.entries(catalog)
        .filter(([, message]) => /ZQ[A-Z0-9_]+Z/.test(message))
        .map(([id]) => id);
      expect(leaked).toEqual([]);
    },
  );

  it("ships a populated Traditional Chinese catalog", async () => {
    const [english, traditional] = await Promise.all([
      loadCatalog("en"),
      loadCatalog("zh-TW"),
    ]);
    expect(traditional["Settings"]).toBe("設定");
    expect(traditional["Cancel"]).toBe("取消");
    expect(traditional["Settings"]).not.toBe(english["Settings"]);
    expect(traditional["_meta.translation_status"]).toContain(
      "Traditional Chinese",
    );
  });

  it("ships a populated Russian catalog with explicit provenance", async () => {
    const [english, russian] = await Promise.all([
      loadCatalog("en"),
      loadCatalog("ru"),
    ]);
    expect(russian["Settings"]).toBe("Настройки");
    expect(russian["Cancel"]).toBe("Отмена");
    expect(russian["Settings"]).not.toBe(english["Settings"]);
    expect(russian["_meta.translation_status"]).toContain("machine seed");
  });

  it.each(SUPPORTED_LOCALE_FILENAMES)(
    "%s catalog has no orphan keys",
    async (locale) => {
      const [english, catalog] = await Promise.all([
        loadCatalog(DEFAULT_LOCALE),
        loadCatalog(locale),
      ]);
      const orphans = Object.keys(catalog).filter(
        (key) => !key.startsWith(META_PREFIX) && !(key in english),
      );
      expect(orphans).toEqual([]);
    },
  );
});
