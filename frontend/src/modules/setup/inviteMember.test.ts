import { beforeEach, describe, expect, it, vi } from "vitest";

const apiFetch = vi.fn();
const listMembers = vi.fn();
const lookupMemberCandidates = vi.fn();
const addMember = vi.fn();

vi.mock("@/api/client", async () => {
  const response = await import("@/api/response");
  return { apiFetch, ApiRequestError: response.ApiRequestError };
});
vi.mock("@/modules/members/api", () => ({
  listMembers,
  lookupMemberCandidates,
  addMember,
}));

const { ApiRequestError } = await import("@/api/response");
const { inviteToProject, isValidEmail, seatsRemaining } = await import(
  "./inviteMember"
);

const roles = {
  role_options: [
    // the seeded built-in project roles (0439_role_definitions)
    { id: "r-member", name: "Viewer", builtin: true },
    { id: "r-editor", name: "Editor", builtin: true },
    { id: "r-admin", name: "Admin", builtin: true },
    { id: "r-custom", name: "Admin", builtin: false },
  ],
};

beforeEach(() => {
  vi.clearAllMocks();
  vi.stubGlobal("window", { location: { origin: "https://lodge.test" } });
  listMembers.mockResolvedValue(roles);
});

describe("inviteToProject", () => {
  it("creates the account with a setup link then adds the member", async () => {
    apiFetch.mockResolvedValue({
      id: "u1",
      email: "a@b.co",
      password_setup_path: "/set-password?token=t",
      setup_email_sent: false,
    });
    const outcome = await inviteToProject("p1", " a@b.co ", "admin");
    expect(JSON.parse(apiFetch.mock.calls[0][1].body)).toEqual({
      email: "a@b.co",
      display_name: "a",
      issue_setup_link: true,
    });
    expect(addMember).toHaveBeenCalledWith("p1", "u1", "r-admin");
    expect(outcome.setupUrl).toBe("https://lodge.test/set-password?token=t");
    expect(outcome.existingAccount).toBe(false);
  });

  it("adds an existing account when creation conflicts", async () => {
    apiFetch.mockRejectedValue(
      new ApiRequestError({ status: 409, message: "exists" }),
    );
    lookupMemberCandidates.mockResolvedValue([
      { id: "u9", email: "A@B.co", display_name: null },
    ]);
    const outcome = await inviteToProject("p1", "a@b.co", "member");
    expect(addMember).toHaveBeenCalledWith("p1", "u9", "r-member");
    expect(outcome.existingAccount).toBe(true);
  });

  it("surfaces other creation errors such as a seat limit", async () => {
    apiFetch.mockRejectedValue(
      new ApiRequestError({ status: 403, message: "Seat limit reached" }),
    );
    await expect(inviteToProject("p1", "a@b.co", "member")).rejects.toThrow(
      "Seat limit reached",
    );
    expect(addMember).not.toHaveBeenCalled();
  });
});

describe("helpers", () => {
  it("validates emails", () => {
    expect(isValidEmail("a@b.co")).toBe(true);
    expect(isValidEmail("nope")).toBe(false);
  });
  it("computes remaining seats", () => {
    expect(seatsRemaining(3, null)).toBeNull();
    expect(seatsRemaining(3, 5)).toBe(2);
    expect(seatsRemaining(6, 5)).toBe(0);
  });
});
