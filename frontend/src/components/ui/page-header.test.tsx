// @vitest-environment jsdom
import { describe, expect, it } from "vitest";
import { Detail, PageHeader, Pane } from "./page-header";
import { mount, query } from "./__tests__/mount";

describe("PageHeader", () => {
  it("renders a page title as h1 with its parts", async () => {
    const { host } = await mount(
      <PageHeader
        level={1}
        title="Access control"
        meta={<span>Tenant</span>}
        description="Who can see what"
        actions={<button type="button">New</button>}
      />,
    );
    expect(query(host, "h1").textContent).toBe("Access control");
    expect(host.textContent).toContain("Tenant");
    expect(query(host, "p").textContent).toBe("Who can see what");
    expect(query(host, "button").textContent).toBe("New");
  });

  it("defaults to a detail-column h2 and skips empty parts", async () => {
    const { host } = await mount(<PageHeader title="Finance" />);
    expect(query(host, "h2").textContent).toBe("Finance");
    expect(host.querySelector("p")).toBeNull();
  });
});

describe("Pane and Detail", () => {
  it("bound the detail column width", async () => {
    const { host } = await mount(
      <Pane>
        <Detail wide>body</Detail>
      </Pane>,
    );
    expect(host.innerHTML).toContain("max-w-6xl");
  });
});
