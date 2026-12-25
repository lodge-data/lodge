import { describe, expect, it } from "vitest";

import {
  defineMessage,
  defineSourceText,
  interpolateMessage,
  getActiveLocale,
  isSupportedLocale,
  normalizeLocale,
  setActiveLocale,
  setSourceTextTranslator,
  translateMessage,
} from "../src/lib/i18n";
import { loadUniverLocale } from "../src/modules/spreadsheet/univerLocale";
import { buildCollaboraIframeSrc } from "../src/modules/document-workspaces/collaboraLocale";

describe("i18n catalog helpers", () => {
  it("falls back to the default message when catalogs do not contain an id", () => {
    const descriptor = defineMessage("example.missing", "Hello {name}");

    expect(
      translateMessage({}, {}, descriptor.id, descriptor.defaultMessage, {
        name: "Ada",
      }),
    ).toBe("Hello Ada");
  });

  it("renders missing ICU values verbatim instead of crashing the tree", () => {
    // Dynamic runtime text reaches the translator as a template, so a
    // placeholder with no value must degrade to visible-but-broken copy
    // (caught by the i18n catalog checks at build time), never a render
    // crash caught by an ErrorBoundary.
    expect(
      translateMessage(
        { "common.greeting": "Bonjour {name} {missing}" },
        { "common.greeting": "Hello {name}" },
        "common.greeting",
        "Hi {name}",
        { name: "Ada" },
      ),
    ).toBe("Bonjour Ada {missing}");
  });

  it("renders ICU-malformed dynamic text verbatim instead of throwing", () => {
    // Regression: backend failure diagnostics such as SQLAlchemy errors
    // contain ``[parameters: {'key': ...}]``; the ICU parser rejects the
    // brace with MALFORMED_ARGUMENT and used to crash the render tree.
    const diagnostic =
      "OperationalError: SSL connection closed\n[parameters: {'project_branch_id': UUID('aaaaaaaa')}]";
    expect(interpolateMessage(diagnostic)).toBe(diagnostic);
    expect(translateMessage({}, {}, diagnostic, diagnostic)).toBe(diagnostic);
  });

  it("interpolates boolean and numeric values without dropping falsey data", () => {
    expect(
      interpolateMessage("{count} results, enabled={enabled}", {
        count: 0,
        enabled: false,
      }),
    ).toBe("0 results, enabled=false");
  });

  it("supports ICU plural rules using the active locale", () => {
    expect(
      interpolateMessage(
        "{count, plural, one {# result} other {# results}}",
        { count: 2 },
        "en",
      ),
    ).toBe("2 results");
  });

  it("localizes dynamic messages without changing string model contracts", () => {
    setSourceTextTranslator((descriptor, values) =>
      translateMessage(
        { "{count} files": "{count} 個檔案" },
        {},
        descriptor.id,
        descriptor.defaultMessage,
        values ?? descriptor.values,
        "zh-TW",
      ),
    );
    try {
      expect(defineSourceText("{count} files", { count: 3 })).toBe("3 個檔案");
    } finally {
      setSourceTextTranslator(null);
    }
  });
});

describe("locale normalization", () => {
  it("keeps supported locales and folds regional variants to their base", () => {
    expect(normalizeLocale("en")).toBe("en");
    expect(normalizeLocale("en-US")).toBe("en");
    expect(normalizeLocale("fr-CA")).toBe("fr");
    expect(normalizeLocale("ru-RU")).toBe("ru");
    expect(normalizeLocale("pt-br")).toBe("pt-BR");
    expect(normalizeLocale("zh-Hans")).toBe("zh-CN");
    expect(normalizeLocale("zh-HK")).toBe("zh-TW");
  });

  it("falls back to English for unsupported or blank values", () => {
    expect(normalizeLocale("")).toBe("en");
    expect(normalizeLocale("zz-ZZ")).toBe("en");
  });

  it("does not report unsupported locales as supported through fallback", () => {
    expect(isSupportedLocale("zh-TW")).toBe(true);
    expect(isSupportedLocale("zz-ZZ")).toBe(false);
  });

  it("tracks the explicit locale used by non-component formatters", () => {
    setActiveLocale("zh-Hant-TW");
    expect(getActiveLocale()).toBe("zh-TW");
    setActiveLocale("en");
  });
});

describe("embedded editor locale", () => {
  it("loads Univer's native Russian language pack", async () => {
    const bundle = await loadUniverLocale("ru-RU");
    expect(bundle.code).toBe("ruRU");
    expect(bundle.messages).toBeTruthy();
  });

  it("loads Univer's native Traditional Chinese language pack", async () => {
    const bundle = await loadUniverLocale("zh-Hant-TW");
    expect(bundle.code).toBe("zhTW");
    expect(bundle.messages).toBeTruthy();
  });

  it("passes Traditional Chinese to Collabora", () => {
    const url = new URL(
      buildCollaboraIframeSrc(
        {
          cool_url: "https://office.example/cool.html",
          wopi_src: "https://lodge.example/wopi/files/1",
          access_token: "token",
          access_token_ttl: 123,
          view_only: false,
        },
        "zh-TW",
      ),
    );
    expect(url.searchParams.get("lang")).toBe("zh-TW");
  });
});
