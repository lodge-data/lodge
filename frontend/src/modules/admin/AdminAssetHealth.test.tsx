import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

const access = vi.hoisted(() => ({
  systemAdmin: false,
  scheduledTasks: false,
}));

vi.mock("@/hooks/useAdminAccess", () => ({
  useAdminCan: () => ({
    can: () => true,
    canOpen: (path: string) =>
      path === "/admin/scheduled-tasks" ? access.scheduledTasks : true,
    systemAdmin: access.systemAdmin,
    administrator: true,
  }),
}));

import { AdminAssetHealth } from "./AdminAssetHealth";

function render() {
  return renderToStaticMarkup(
    <MemoryRouter>
      <AdminAssetHealth />
    </MemoryRouter>,
  );
}

describe("AdminAssetHealth", () => {
  beforeEach(() => {
    access.systemAdmin = false;
    access.scheduledTasks = false;
  });

  it("hides compute-run status and controls from a tenant caller", () => {
    const html = render();
    expect(html).not.toContain("Queue compute");
    expect(html).not.toContain("No health compute run recorded");
    expect(html).not.toContain("/admin/scheduled-tasks");
  });

  it("shows compute-run status and controls to a system admin", () => {
    access.systemAdmin = true;
    access.scheduledTasks = true;
    const html = render();
    expect(html).toContain("Queue compute");
    expect(html).toContain("No health compute run recorded");
    expect(html).toContain("/admin/scheduled-tasks");
  });
});
