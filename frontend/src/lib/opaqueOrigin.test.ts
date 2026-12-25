import { afterEach, describe, expect, it } from "vitest";

import { hasOpaqueOrigin } from "./opaqueOrigin";

const ORIGINAL_ORIGIN = Object.getOwnPropertyDescriptor(globalThis, "origin");
const ORIGINAL_LOCATION = Object.getOwnPropertyDescriptor(globalThis, "location");

function define(property: string, descriptor: PropertyDescriptor): void {
  Object.defineProperty(globalThis, property, { configurable: true, ...descriptor });
}

afterEach(() => {
  // Both, every time. Leaving one behind lets the next test short circuit on
  // it, which is how the throwing-origin case silently stopped being tested.
  for (const [property, original] of [
    ["origin", ORIGINAL_ORIGIN],
    ["location", ORIGINAL_LOCATION],
  ] as const) {
    if (original) Object.defineProperty(globalThis, property, original);
    else Reflect.deleteProperty(globalThis, property);
  }
});

describe("hasOpaqueOrigin", () => {
  it("recognises the string 'null' a sandboxed frame reports", () => {
    define("origin", { value: "null" });
    define("location", { value: { origin: "null" } });
    expect(hasOpaqueOrigin()).toBe(true);
  });

  it("does not mistake a real origin for an opaque one", () => {
    define("origin", { value: "https://lodgeplatform.com" });
    define("location", { value: { origin: "https://lodgeplatform.com" } });
    expect(hasOpaqueOrigin()).toBe(false);
  });

  it("assumes no origin when it cannot be read", () => {
    // Every source has to throw, or the check short circuits on whichever one
    // still answers and this stops exercising the catch at all.
    const throwing = {
      get() {
        throw new Error("blocked");
      },
    };
    define("origin", throwing);
    define("location", throwing);
    expect(hasOpaqueOrigin()).toBe(true);
  });
});
