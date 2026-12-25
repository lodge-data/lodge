import { describe, expect, it, vi } from "vitest";
import { publicAppOperationSession } from "./publicAppOperationSession";
import type { OrganizationExchange } from "./publicOrganizationSignIn";

const LINK = `exapp_${"b".repeat(48)}`;
const CREDENTIAL = `lov_${"b".repeat(48)}`;

describe("Lodge-only public app operation session", () => {
  it("shares only the credential exchange, not mutations, and holds the result in memory", async () => {
    let release!: (value: OrganizationExchange) => void;
    const exchange = vi.fn(() => new Promise<OrganizationExchange>((resolve) => { release = resolve; }));
    const token = { current: null as string | null };
    const session = publicAppOperationSession(LINK, token, exchange);
    const first = session.acquire();
    const second = session.acquire();
    expect(exchange).toHaveBeenCalledExactlyOnceWith(LINK);
    release({ status: "issued", credential: CREDENTIAL });
    expect(await first).toBe(CREDENTIAL);
    expect(await second).toBe(CREDENTIAL);
    expect(await session.acquire()).toBe(CREDENTIAL);
    expect(exchange).toHaveBeenCalledTimes(1);
    expect(token.current).toBe(CREDENTIAL);
  });

  it("does not accept a result from an invalidated or departed session", async () => {
    let release!: (value: OrganizationExchange) => void;
    const exchange = vi.fn().mockImplementationOnce(() => new Promise<OrganizationExchange>((resolve) => { release = resolve; }))
      .mockResolvedValueOnce({ status: "issued", credential: "lov_next_person" });
    const token = { current: null as string | null };
    const session = publicAppOperationSession(LINK, token, exchange);
    const first = session.acquire();
    session.invalidate();
    release({ status: "issued", credential: CREDENTIAL });
    expect(await first).toBeNull();
    expect(token.current).toBeNull();
    expect(await session.acquire()).toBe("lov_next_person");
  });

  it("leaves an anonymous visitor signed out without navigating or replaying", async () => {
    const exchange = vi.fn(async (): Promise<OrganizationExchange> => ({ status: "signed_out" }));
    const session = publicAppOperationSession(LINK, { current: null }, exchange);
    expect(await session.acquire()).toBeNull();
    expect(exchange).toHaveBeenCalledTimes(1);
  });

  it.each([["failed", 502], ["unavailable", 403]] as const)("distinguishes %s from a missing session", async (status, expected) => {
    const exchange = vi.fn(async (): Promise<OrganizationExchange> => ({ status }));
    const session = publicAppOperationSession(LINK, { current: null }, exchange);
    await expect(session.acquire()).rejects.toMatchObject({ status: expected, code: "operation_sign_in_unavailable" });
    expect(exchange).toHaveBeenCalledTimes(1);
  });
});
