import { describe, expect, it, vi } from "vitest";
import {
  readGuestGoogleOutcome,
  readGuestLink,
  settleGuestLink,
} from "./publicGuestSignIn";

const SECRET = "lgl_" + "a".repeat(43);

function at(hash: string) {
  const replaceState = vi.fn();
  return {
    env: {
      location: { origin: "https://lodge.test", pathname: "/a/pub_x", search: "?tab=1", hash },
      history: { state: null, replaceState },
    },
    replaceState,
  };
}

describe("what Google sign-in brings back in the address", () => {
  it("reads a link issued after Google sign-in like an emailed one", () => {
    expect(readGuestLink(at(`#lodge_guest_link=${SECRET}`).env)).toBe(SECRET);
  });

  it.each(["failed", "not_invited"] as const)("reads the %s outcome", (outcome) => {
    expect(readGuestGoogleOutcome(at(`#lodge_guest_google=${outcome}`).env)).toBe(outcome);
  });

  it("ignores an outcome it does not know", () => {
    expect(readGuestGoogleOutcome(at("#lodge_guest_google=welcome").env)).toBeNull();
    expect(readGuestGoogleOutcome(at("").env)).toBeNull();
  });

  it("clears the outcome from the address bar as it does a link secret", () => {
    for (const hash of ["#lodge_guest_google=failed", `#lodge_guest_link=${SECRET}`]) {
      const { env, replaceState } = at(hash);
      settleGuestLink(env);
      expect(replaceState).toHaveBeenCalledWith(null, "", "/a/pub_x?tab=1");
    }
    const untouched = at("#section");
    settleGuestLink(untouched.env);
    expect(untouched.replaceState).not.toHaveBeenCalled();
  });
});
