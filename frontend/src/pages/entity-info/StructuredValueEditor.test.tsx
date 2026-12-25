import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import { StructuredValueEditor } from "./StructuredValueEditor";

describe("StructuredValueEditor", () => {
  it("renders nested profile values as labeled controls instead of raw JSON", () => {
    const markup = renderToStaticMarkup(
      <StructuredValueEditor
        value={{ address: { city: "Belvidere" }, tags: ["alumni", "bios"] }}
        onChange={vi.fn()}
      />,
    );

    expect(markup).toContain('value="address"');
    expect(markup).toContain(">Belvidere</textarea>");
    expect(markup).toContain('value="tags"');
    expect(markup).toContain("Add item");
    expect(markup).toContain("Add field");
    expect(markup).not.toContain("{&quot;address&quot;");
  });

  it("keeps number and boolean types explicit", () => {
    const number = renderToStaticMarkup(
      <StructuredValueEditor value={5.5} onChange={vi.fn()} />,
    );
    const boolean = renderToStaticMarkup(
      <StructuredValueEditor value onChange={vi.fn()} />,
    );

    expect(number).toContain('type="number"');
    expect(boolean).toContain('<option value="true" selected="">True</option>');
  });
});
