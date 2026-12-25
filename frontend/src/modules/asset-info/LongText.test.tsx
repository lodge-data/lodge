import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { LONG_TEXT_LIMIT, LongText } from "./LongText";
import { PropertiesList } from "./PropertiesList";

describe("LongText", () => {
  it("renders short text whole, with no toggle", () => {
    const markup = renderToStaticMarkup(<LongText text="Production stop risk" />);
    expect(markup).toContain("Production stop risk");
    expect(markup).not.toContain("<button");
  });

  it("shows a preview and a Show all toggle for long text", () => {
    const text = "-111.6513,35.1983;".repeat(200);
    const markup = renderToStaticMarkup(<LongText text={text} />);
    expect(text.length).toBeGreaterThan(LONG_TEXT_LIMIT);
    expect(markup).not.toContain(text);
    expect(markup).toContain(`${text.slice(0, 240)}…`);
    expect(markup).toContain(`Show all ${new Intl.NumberFormat("en").format(text.length)} characters`);
    expect(markup).toContain('aria-expanded="false"');
  });

  it("is what PropertiesList uses for string values", () => {
    const text = "x".repeat(LONG_TEXT_LIMIT + 1);
    const markup = renderToStaticMarkup(<PropertiesList value={text} />);
    expect(markup).toContain("long-text-value");
  });
});
