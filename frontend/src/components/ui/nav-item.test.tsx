// @vitest-environment jsdom
import { IconHome } from "@tabler/icons-react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { NavItem } from "./nav-item";
import { click, key, mount, query } from "./__tests__/mount";

describe("NavItem", () => {
  it("follows the route for its active pill", async () => {
    const { host } = await mount(
      <MemoryRouter initialEntries={["/admin/users"]}>
        <NavItem icon={IconHome} label="Users" to="/admin/users" />
        <NavItem icon={IconHome} label="Groups" to="/admin/groups" />
      </MemoryRouter>,
    );
    const [users, groups] = host.querySelectorAll("a");
    expect(users.getAttribute("aria-current")).toBe("page");
    expect(users.className).toContain("bg-surface-active");
    expect(groups.className).not.toContain("bg-surface-active");
    expect(groups.className).toContain("hover:bg-foreground/[0.06]");
  });

  it("lets an explicit active state win over the route", async () => {
    const { host } = await mount(
      <MemoryRouter initialEntries={["/admin/users/42"]}>
        <NavItem label="Users" to="/admin/users" end active />
      </MemoryRouter>,
    );
    expect(query(host, "a").className).toContain("bg-surface-active");
  });

  it("is a button with an action when it has no route", async () => {
    const onClick = vi.fn();
    const { host } = await mount(
      <NavItem icon={IconHome} label="New chat" active onClick={onClick} />,
    );
    const button = query(host, "button");
    expect(button.getAttribute("aria-current")).toBe("page");
    await click(button);
    expect(onClick).toHaveBeenCalledOnce();
  });

  it("shows only its icon when collapsed", async () => {
    const { host } = await mount(
      <NavItem
        icon={IconHome}
        label="Home"
        collapsed
        trailing={<span>3</span>}
        onClick={() => undefined}
      />,
    );
    const button = query(host, "button");
    expect(button.textContent).toBe("");
    expect(button.getAttribute("aria-label")).toBe("Home");
    expect(button.querySelector("svg")).not.toBeNull();
  });

  it("takes a compact size in workspace rails", async () => {
    const { host } = await mount(
      <NavItem
        label="Types"
        density="compact"
        trailing={<span>12</span>}
        onClick={() => undefined}
      />,
    );
    const button = query(host, "button");
    expect(button.className).toContain("h-7");
    expect(button.textContent).toBe("Types12");
  });

  it("passes other DOM props through for asChild triggers", async () => {
    const onKeyDown = vi.fn();
    const { host } = await mount(
      <MemoryRouter>
        <NavItem
          label="Users"
          to="/admin/users"
          data-state="closed"
          onKeyDown={onKeyDown}
        />
      </MemoryRouter>,
    );
    const link = query(host, "a");
    expect(link.dataset.state).toBe("closed");
    await key(link, "Enter");
    expect(onKeyDown).toHaveBeenCalledOnce();
  });
});
