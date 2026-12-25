// @vitest-environment jsdom
import { describe, expect, it, vi } from "vitest";
import {
  DetailsPanel,
  DetailsSection,
  Fact,
  Facts,
  PillButton,
} from "./details-panel";
import { click, mount, query } from "./__tests__/mount";

describe("DetailsPanel", () => {
  it("is a labelled panel whose first button closes it", async () => {
    const onClose = vi.fn();
    const onOpen = vi.fn();
    const { host } = await mount(
      <DetailsPanel
        data-library-details=""
        label="Details"
        title="Revenue.csv"
        onClose={onClose}
      >
        <DetailsSection title="File details">
          <Facts>
            <Fact label="Type">Table</Fact>
          </Facts>
        </DetailsSection>
        <PillButton tone="primary" onClick={onOpen}>
          Open
        </PillButton>
      </DetailsPanel>,
    );
    const panel = query(host, "aside");
    expect(panel.getAttribute("aria-label")).toBe("Details");
    expect(panel.hasAttribute("data-library-details")).toBe(true);
    expect(query(host, "h2").textContent).toBe("Revenue.csv");
    expect(query(host, "dt").textContent).toBe("Type");
    expect(query(host, "dd").textContent).toBe("Table");
    const first = query(host, "[data-library-details] button");
    expect(first.getAttribute("aria-label")).toBe("Close details");
    await click(first);
    expect(onClose).toHaveBeenCalledOnce();
    await click([...host.querySelectorAll("button")].at(-1)!);
    expect(onOpen).toHaveBeenCalledOnce();
  });
});
