import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { LoadingView } from "@/modules/asset-info/AssetInfoSkeletons";
import { SummaryLoading } from "./AssetInspectorSidebar";

describe("summary loading copy", () => {
  it("names the wait instead of showing bare bars", () => {
    const markup = renderToStaticMarkup(<SummaryLoading />);
    expect(markup).toContain("Loading the summary");
  });

  it("says the summary is being written once the wait is generation", () => {
    // An entity's first read has a model write the summary; after a couple of
    // seconds the wait is that, not a slow fetch.
    const markup = renderToStaticMarkup(<SummaryLoading generating />);
    expect(markup).toContain("Writing the summary");
    expect(markup).not.toContain("Loading the summary");
  });

  it("shows the asset page's loading label as words, not only to screen readers", () => {
    const markup = renderToStaticMarkup(
      <LoadingView label="Loading entity profile" />,
    );
    expect(markup).toContain(">Loading entity profile<");
  });
});
