import { readFileSync } from "node:fs";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { ConnectorLogo } from "./ConnectorLogo";

describe("bundled connector brand logos", () => {
  it.each([
    ["jira", "Jira Cloud", "jira.svg"],
    ["asana", "Asana", "asana.svg"],
    ["slack", "Slack", "slack.png"],
    ["hubspot", "HubSpot", "hubspot.png"],
    ["salesloft", "Salesloft", "salesloft.svg"],
    ["zoominfo", "ZoomInfo", "zoominfo.svg"],
    ["epicor", "Epicor", "epicor.png"],
    ["paperless_parts", "Paperless Parts", "paperless-parts.png"],
  ])(
    "renders %s with a bundled brand asset and accessible name",
    (type, label, file) => {
      const html = renderToStaticMarkup(<ConnectorLogo connectorType={type} />);
      expect(html).toContain(`<img src="/connector-logos/${file}"`);
      expect(html).toContain(`alt="${label}"`);
      const asset = readFileSync(`public/connector-logos/${file}`);
      if (file.endsWith(".svg")) {
        expect(asset.toString()).toContain("<svg");
        expect(asset.toString()).not.toMatch(/<script|<foreignObject|href=/i);
      } else {
        expect(asset.subarray(0, 8).toString("hex")).toBe("89504e470d0a1a0a");
      }
    },
  );
});

describe("connectors without a bundled brand mark", () => {
  it.each([
    ["snowflake", "Snowflake"],
    ["salesforce", "Salesforce"],
    ["quo", "Quo"],
  ])("renders %s as the generic plug icon named after the service", (type, label) => {
    const html = renderToStaticMarkup(<ConnectorLogo connectorType={type} />);
    expect(html).toContain("tabler-icon-plug");
    expect(html).toContain(`aria-label="${label}"`);
    expect(html).not.toContain("<img");
  });

  it("renders an unknown type as the same icon", () => {
    const html = renderToStaticMarkup(<ConnectorLogo connectorType="not_registered" />);
    expect(html).toContain("tabler-icon-plug");
    expect(html).toContain('aria-label="connector"');
  });
});
