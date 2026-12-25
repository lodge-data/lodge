import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/hooks/useAdminAccess", () => ({
  useAdminCan: () => ({ mayConfer: () => true }),
}));
vi.mock("@/components/ui/dialog", () => ({
  Dialog: ({ open, children }: { open: boolean; children: unknown }) =>
    open ? <div>{children as never}</div> : null,
  DialogContent: ({ children }: { children: unknown }) => (
    <div>{children as never}</div>
  ),
  DialogHeader: ({ children }: { children: unknown }) => (
    <div>{children as never}</div>
  ),
  DialogTitle: ({ children }: { children: unknown }) => (
    <h2>{children as never}</h2>
  ),
  DialogDescription: ({ children }: { children: unknown }) => (
    <p>{children as never}</p>
  ),
}));

import { UserRolesDialog } from "./UserRolesDialog";

describe("UserRolesDialog", () => {
  it("names the person and is closed without one", () => {
    const user = {
      id: "u1",
      email: "pat@example.com",
      display_name: "Pat",
      tenant_id: "t1",
    };
    const open = renderToStaticMarkup(
      <UserRolesDialog
        user={user}
        roles={[]}
        onClose={() => undefined}
        onChanged={() => undefined}
      />,
    );
    expect(open).toContain("Roles for Pat");
    expect(open).toContain("Loading roles");

    const closed = renderToStaticMarkup(
      <UserRolesDialog
        user={null}
        roles={[]}
        onClose={() => undefined}
        onChanged={() => undefined}
      />,
    );
    expect(closed).toBe("");
  });
});
