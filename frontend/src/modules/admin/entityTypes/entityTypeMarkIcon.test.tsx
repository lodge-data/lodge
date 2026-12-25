import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { entityTypeMarkIcon } from "./entityTypeMarkIcon";

describe("entity type mark", () => {
  it("draws the type's chosen color at the requested size", () => {
    const markup = renderToStaticMarkup(
      createElement(entityTypeMarkIcon("user", "#7c3aed"), { size: 76 }),
    );
    expect(markup).toContain("color:#7c3aed");
    expect(markup).toContain("width:76px");
    expect(markup).not.toContain("text-muted-foreground");
  });

  it("stays muted when the type has no color", () => {
    const markup = renderToStaticMarkup(
      createElement(entityTypeMarkIcon("user", null), { className: "h-7 w-7" }),
    );
    expect(markup).toContain("text-muted-foreground");
    expect(markup).toContain("h-7 w-7");
    expect(markup).not.toContain("width:");
  });

  it("keeps one component per icon and color", () => {
    expect(entityTypeMarkIcon("user", "#7c3aed")).toBe(
      entityTypeMarkIcon("user", "#7c3aed"),
    );
    expect(entityTypeMarkIcon("user", "#7c3aed")).not.toBe(
      entityTypeMarkIcon("user", "#000000"),
    );
  });
});
