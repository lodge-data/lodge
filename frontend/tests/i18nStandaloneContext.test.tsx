import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it } from "vitest";

import {
  setStandaloneI18n,
  useI18n,
  type I18nContextValue,
} from "@/lib/i18n/context";

function OutsideProviderCopy() {
  const { t } = useI18n();
  return <span>{t("Disaster recovery")}</span>;
}

afterEach(() => setStandaloneI18n(null));

describe("standalone i18n context", () => {
  it("uses the active application translator outside the provider tree", () => {
    setStandaloneI18n({
      locale: "zh-TW",
      t: (message) =>
        message === "Disaster recovery" ? "災難復原" : String(message),
    } as I18nContextValue);

    expect(renderToStaticMarkup(<OutsideProviderCopy />)).toContain(
      "災難復原",
    );
  });

  it("returns to the English fallback when the application provider unmounts", () => {
    setStandaloneI18n(null);

    expect(renderToStaticMarkup(<OutsideProviderCopy />)).toContain(
      "Disaster recovery",
    );
  });
});
