import { describe, expect, it } from "vitest";
import * as portableSdk from "../../../../sdks/typescript/src/index";
import { APP_SDK_MODULE_SOURCE } from "./appSdkModule";

const directExports = Array.from(
  APP_SDK_MODULE_SOURCE.matchAll(/export const\s+([A-Za-z][A-Za-z0-9]*)/g),
  (match) => match[1],
);
const destructuredExports = Array.from(
  APP_SDK_MODULE_SOURCE.matchAll(/export const\s*\{([^}]+)\}\s*=/g),
  (match) =>
    match[1]
      .split(",")
      .map((name) => name.trim())
      .filter(Boolean),
).flat();
const embeddedExports = [...directExports, ...destructuredExports];
const hostOnlyExports: Readonly<Record<string, string>> = {
  getOutbox: "The preview supplies its current project and user authority.",
  updateOutbox: "Sending is managed through the signed-in project preview.",
  searchAddresses:
    "The project preview hosts the managed geocoder behind Lodge project access, IRB, and export controls.",
  signOut:
    "The Lodge host owns verified-guest session cookies; external identity-provider apps sign out through their own provider.",
};

describe("portable App Workspace SDK parity", () => {
  it("publishes every workspace function or records why it requires the host", () => {
    expect(embeddedExports.length).toBeGreaterThan(0);
    for (const name of embeddedExports) {
      if (hostOnlyExports[name]) continue;
      expect(typeof portableSdk[name as keyof typeof portableSdk], name).toBe(
        "function",
      );
    }
  });

  it("keeps host-only exceptions explicit and rejects stale exceptions", () => {
    for (const [name, reason] of Object.entries(hostOnlyExports)) {
      expect(reason.trim(), name).not.toBe("");
      expect(embeddedExports, name).toContain(name);
      expect(
        name in portableSdk,
        `${name} is now portable; remove its exception`,
      ).toBe(false);
    }
  });
});
