import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { PublicGraphHeaderLinks } from "./PublicGraphHeaderLinks";

describe("PublicGraphHeaderLinks", () => {
  it("renders distinct dataset and community destinations", () => {
    const html = renderToStaticMarkup(
      <PublicGraphHeaderLinks
        promotion={{
          label: "Dataset",
          url: "https://github.com/lodge-data/upper-midwest-food-supply-network",
        }}
        onPromotionClick={() => {}}
        onCommunityClick={() => {}}
      />,
    );

    expect(html).toContain(">Dataset<");
    expect(html).toContain(
      "https://github.com/lodge-data/upper-midwest-food-supply-network",
    );
    expect(html).toContain(">Community<");
    expect(html).toContain(
      "https://join.slack.com/t/lodge-6639/shared_invite/zt-44vlyswzr-Ekc_~~lwhpSOgikx7zdZcg",
    );
  });

  it("keeps the community link when no dataset promotion is configured", () => {
    const html = renderToStaticMarkup(
      <PublicGraphHeaderLinks
        onPromotionClick={() => {}}
        onCommunityClick={() => {}}
      />,
    );

    expect(html).not.toContain(">Dataset<");
    expect(html).toContain(">Community<");
  });
});
