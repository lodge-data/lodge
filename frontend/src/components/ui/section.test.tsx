// @vitest-environment jsdom
import { describe, expect, it, vi } from "vitest";
import { AddButton, ErrorNote, Section } from "./section";
import { click, mount, query } from "./__tests__/mount";

describe("Section", () => {
  it("pads its content under a titled header", async () => {
    const { host } = await mount(
      <Section
        title="Members"
        description="People with this role"
        actions={<button type="button">Add</button>}
      >
        body
      </Section>,
    );
    expect(query(host, "h3").textContent).toBe("Members");
    expect(query(host, "header").textContent).toContain(
      "People with this role",
    );
    expect(query(host, "header button").textContent).toBe("Add");
    expect(query(host, "section > div").className).toContain("p-4");
  });

  it("runs tables edge to edge when flush", async () => {
    const { host } = await mount(
      <Section title="Members" flush>
        <table />
      </Section>,
    );
    expect(query(host, "section > div").className).toContain("overflow-x-auto");
  });
});

describe("ErrorNote", () => {
  it("renders nothing without a message", async () => {
    const { host } = await mount(<ErrorNote>{""}</ErrorNote>);
    expect(host.innerHTML).toBe("");
  });

  it("announces a message as an alert", async () => {
    const { host } = await mount(<ErrorNote>Save failed</ErrorNote>);
    expect(query(host, '[role="alert"]').textContent).toBe("Save failed");
  });
});

describe("AddButton", () => {
  it("adds on click", async () => {
    const onClick = vi.fn();
    const { host } = await mount(
      <AddButton onClick={onClick}>Add condition</AddButton>,
    );
    await click(query(host, "button"));
    expect(onClick).toHaveBeenCalledOnce();
  });
});
