import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { TooltipProvider } from "@/components/ui/tooltip";
import { UserRowActions } from "./UserRowActions";
import type { User } from "./userManagementTypes";

function member(overrides: Partial<User> = {}): User {
  return {
    id: "u1",
    email: "dana@plant.example",
    display_name: "Dana",
    is_active: true,
    is_admin: false,
    tenant_id: "t1",
    auth_provider: "local",
    force_password_change: false,
    ...overrides,
  };
}

function render(user: User, { actorIsAdmin = true, isSelf = false } = {}) {
  return renderToStaticMarkup(
    <MemoryRouter>
      <TooltipProvider>
        <UserRowActions
          user={user}
          isSelf={isSelf}
          canOpen={() => false}
          canManageUsers
          canActOn
          actorIsAdmin={actorIsAdmin}
          onManageRoles={vi.fn()}
          onRevokeSessions={vi.fn()}
          onPasswordSetupLink={vi.fn()}
          onChangeEmail={vi.fn()}
          onToggleActive={vi.fn()}
          onDelete={vi.fn()}
        />
      </TooltipProvider>
    </MemoryRouter>,
  );
}

const CHANGE_EMAIL = 'aria-label="Change login email"';

describe("UserRowActions change login email", () => {
  it.each(["local", "google", "microsoft"])(
    "offers it to an administrator for a %s account",
    (provider) => {
      expect(render(member({ auth_provider: provider }))).toContain(
        CHANGE_EMAIL,
      );
    },
  );

  it.each(["oidc", "saml"])(
    "hides it for a %s account, whose email the identity provider owns",
    (provider) => {
      expect(render(member({ auth_provider: provider }))).not.toContain(
        CHANGE_EMAIL,
      );
    },
  );

  it("hides it from non-administrators and for deactivated accounts", () => {
    expect(render(member(), { actorIsAdmin: false })).not.toContain(
      CHANGE_EMAIL,
    );
    expect(render(member({ is_active: false }))).not.toContain(CHANGE_EMAIL);
  });

  it("disables it on the administrator's own row", () => {
    const tag = render(member(), { isSelf: true }).match(
      /<button[^>]*aria-label="Change login email"[^>]*>/,
    )?.[0];
    expect(tag).toContain('disabled=""');
  });
});
