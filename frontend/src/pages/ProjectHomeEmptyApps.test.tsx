import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { ProjectHomeEmptyApps } from "./ProjectHomeEmptyApps";

describe("ProjectHomeEmptyApps", () => {
  it("sends an empty project directly to the self-built tutorial", () => {
    const markup = renderToStaticMarkup(<ProjectHomeEmptyApps />);

    expect(markup).toContain("Follow the guided tutorial");
    expect(markup).toContain("download the sample data");
    expect(markup).toContain(
      'href="https://docs.lodgelabs.ai/getting-started/guided-walkthrough"',
    );
  });
});
