import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";

import { TabWithCount } from "./TabWithCount";

it("shows the waiting count beside the tab label and hides it at zero", () => {
  const html = renderToStaticMarkup(
    <TabWithCount label="Persona checks" count={36} />,
  );
  expect(html).toContain("Persona checks");
  expect(html).toContain('data-testid="unapproved-count"');
  expect(html).toContain("36 changes waiting for approval");
  expect(
    renderToStaticMarkup(<TabWithCount label="Persona checks" count={0} />),
  ).toBe("Persona checks");
});
