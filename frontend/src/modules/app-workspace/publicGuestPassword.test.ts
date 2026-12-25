import { describe, expect, it } from "vitest";

import {
  dismissPasswordOffer,
  markResetIntent,
  OFFER_SNOOZE_MS,
  passwordOfferDismissed,
  RESET_INTENT_MS,
  takeResetIntent,
} from "./publicGuestPassword";

const LINK = `pub_${"c".repeat(40)}`;

function env(start: number) {
  const items = new Map<string, string>();
  let now = start;
  return {
    items,
    advance: (ms: number) => {
      now += ms;
    },
    keep: {
      getItem: (key: string) => items.get(key) ?? null,
      setItem: (key: string, value: string) => void items.set(key, value),
      removeItem: (key: string) => void items.delete(key),
    },
    now: () => now,
  };
}

describe("what the browser remembers about a guest's password", () => {
  it("offers a reset only once, and only soon after Forgot password", () => {
    const fresh = env(1_000);
    markResetIntent(LINK, fresh);
    expect(takeResetIntent(LINK, fresh)).toBe(true);
    expect(takeResetIntent(LINK, fresh)).toBe(false);

    const stale = env(1_000);
    markResetIntent(LINK, stale);
    stale.advance(RESET_INTENT_MS + 1);
    expect(takeResetIntent(LINK, stale)).toBe(false);
    expect(stale.items.size).toBe(0);
  });

  it("keeps the password offer away for a while after Not now", () => {
    const browser = env(1_000);
    expect(passwordOfferDismissed(LINK, browser)).toBe(false);
    dismissPasswordOffer(LINK, browser);
    expect(passwordOfferDismissed(LINK, browser)).toBe(true);
    browser.advance(OFFER_SNOOZE_MS + 1);
    expect(passwordOfferDismissed(LINK, browser)).toBe(false);
  });
});
