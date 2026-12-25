// @vitest-environment jsdom
import { IconStar } from "@tabler/icons-react";
import { describe, expect, it } from "vitest";
import { ContextMenuItem } from "./context-menu";
import { DropdownMenuItem } from "./dropdown-menu";
import { MenuRow, menuKit } from "./menu-kit";
import { mount } from "./__tests__/mount";

describe("menuKit", () => {
  it("picks context menu parts for right-click menus", () => {
    expect(menuKit(true).Item).toBe(ContextMenuItem);
    expect(menuKit(false).Item).toBe(DropdownMenuItem);
  });
});

describe("MenuRow", () => {
  it("lays out the label and its keyboard hint", async () => {
    const { host } = await mount(
      <MenuRow icon={IconStar} label="Add to Starred" hint="S" />,
    );
    expect(host.textContent).toBe("Add to StarredS");
    expect(host.querySelector("svg")).not.toBeNull();
  });

  it("omits the hint when there is none", async () => {
    const { host } = await mount(<MenuRow icon={IconStar} label="Open" />);
    expect(host.querySelectorAll("span")).toHaveLength(1);
  });
});
