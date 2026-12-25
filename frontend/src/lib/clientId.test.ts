import { afterEach, describe, expect, it, vi } from "vitest";

import { createClientId } from "./clientId";

describe("createClientId", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("uses randomUUID when the origin exposes it", () => {
    vi.stubGlobal("crypto", {
      randomUUID: () => "11111111-1111-4111-8111-111111111111",
    });

    expect(createClientId()).toBe("11111111-1111-4111-8111-111111111111");
  });

  it("creates a UUID with getRandomValues on insecure HTTP origins", () => {
    vi.stubGlobal("crypto", {
      getRandomValues: (bytes: Uint8Array) => {
        bytes.fill(0);
        return bytes;
      },
    });

    expect(createClientId()).toBe("00000000-0000-4000-8000-000000000000");
  });

  it("keeps IDs unique when Web Crypto is unavailable", () => {
    vi.stubGlobal("crypto", undefined);
    vi.spyOn(Date, "now").mockReturnValue(1_700_000_000_000);

    expect(createClientId()).not.toBe(createClientId());
  });
});
