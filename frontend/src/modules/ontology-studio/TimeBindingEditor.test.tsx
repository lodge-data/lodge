import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import { TimeBindingEditor } from "./TimeBindingEditor";
import type { OntologyProperty } from "./schemaApi";
import { validateTimeBinding } from "./schemaApi";

const PROPERTIES: OntologyProperty[] = [
  { name: "onset", type: "date" },
  { name: "expires", type: "date" },
  { name: "headline", type: "string" },
  { name: "severity", type: "number" },
];

function render(
  overrides: Partial<Parameters<typeof TimeBindingEditor>[0]> = {},
) {
  return renderToStaticMarkup(
    <TimeBindingEditor
      properties={PROPERTIES}
      value={{}}
      onChange={vi.fn()}
      {...overrides}
    />,
  );
}

describe("TimeBindingEditor", () => {
  it("offers the type's date and text properties, not its numbers", () => {
    const markup = render();
    expect(markup).toContain("onset");
    expect(markup).toContain("expires");
    // An ingested ISO timestamp lands as a string, so text is offered too.
    expect(markup).toContain("headline");
    // A number is refused: an epoch and a year are indistinguishable.
    expect(markup).not.toContain("severity");
  });

  it("says the type is timeless until a side is bound", () => {
    expect(render()).toContain("Timeless");
    expect(render({ value: { valid_to_property: "expires" } })).toContain(
      "replay clock hides",
    );
  });

  it("asks for a date or text detail when the type has none", () => {
    const markup = render({
      properties: [{ name: "severity", type: "number" }],
    });
    expect(markup).toContain("Add a date or text detail");
  });
});

describe("validateTimeBinding", () => {
  it("accepts an unbound, a one-sided and a two-sided window", () => {
    expect(validateTimeBinding({}, PROPERTIES)).toBeNull();
    expect(
      validateTimeBinding({ valid_from_property: "onset" }, PROPERTIES),
    ).toBeNull();
    expect(
      validateTimeBinding(
        { valid_from_property: "onset", valid_to_property: "expires" },
        PROPERTIES,
      ),
    ).toBeNull();
  });

  it("refuses a non-date property and the same property twice", () => {
    expect(
      validateTimeBinding({ valid_from_property: "headline" }, PROPERTIES),
    ).toBeNull();
    expect(
      validateTimeBinding({ valid_from_property: "severity" }, PROPERTIES),
    ).toContain("date or text detail");
    expect(
      validateTimeBinding({ valid_to_property: "ends" }, PROPERTIES),
    ).toContain("date or text detail");
    expect(
      validateTimeBinding(
        { valid_from_property: "onset", valid_to_property: "onset" },
        PROPERTIES,
      ),
    ).toContain("different details");
  });
});
