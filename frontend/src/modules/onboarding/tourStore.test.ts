import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const claimMyTour = vi.hoisted(() => vi.fn());
vi.mock("@/api/tour", () => ({ claimMyTour }));

function stubStorage(storage: Partial<Storage>) {
  vi.stubGlobal("window", { localStorage: storage });
}

async function loadStore() {
  vi.resetModules();
  return import("./tourStore");
}

function memoryStorage(initial: Record<string, string> = {}) {
  const values = new Map(Object.entries(initial));
  stubStorage({
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => void values.set(key, value),
  });
}

beforeEach(() => {
  claimMyTour.mockReset();
  memoryStorage();
  vi.spyOn(console, "warn").mockImplementation(() => undefined);
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("automatic tour start", () => {
  it("starts only when the account claims it for the first time", async () => {
    const { shouldAutoStartTour } = await loadStore();
    claimMyTour.mockResolvedValueOnce({ claimed: true });
    expect(await shouldAutoStartTour("u1")).toBe(true);

    memoryStorage();
    const fresh = await loadStore();
    claimMyTour.mockResolvedValueOnce({ claimed: false });
    expect(await fresh.shouldAutoStartTour("u1")).toBe(false);
  });

  it("stops asking in this browser once the account has answered", async () => {
    const first = await loadStore();
    claimMyTour.mockResolvedValue({ claimed: false });
    await first.shouldAutoStartTour("u1");
    const reloaded = await loadStore();
    expect(await reloaded.shouldAutoStartTour("u1")).toBe(false);
    expect(claimMyTour).toHaveBeenCalledTimes(1);
  });

  it("asks the server once per page load per person", async () => {
    const { shouldAutoStartTour } = await loadStore();
    claimMyTour.mockResolvedValue({ claimed: true });
    await Promise.all([shouldAutoStartTour("u1"), shouldAutoStartTour("u1")]);
    await shouldAutoStartTour("u1");
    expect(claimMyTour).toHaveBeenCalledTimes(1);
    await shouldAutoStartTour("u2");
    expect(claimMyTour).toHaveBeenCalledTimes(2);
  });

  it("does not restart for someone who finished it in this browser before", async () => {
    memoryStorage({ "lodge.tour.v1.seen.u1": "x" });
    const { shouldAutoStartTour } = await loadStore();
    claimMyTour.mockResolvedValue({ claimed: true });
    expect(await shouldAutoStartTour("u1")).toBe(false);
    expect(claimMyTour).toHaveBeenCalledTimes(1);
  });

  it("starts on a first claim when browser storage is blocked", async () => {
    stubStorage({
      getItem: () => {
        throw new Error("blocked");
      },
      setItem: () => {
        throw new Error("blocked");
      },
    });
    const { shouldAutoStartTour } = await loadStore();
    claimMyTour.mockResolvedValue({ claimed: true });
    expect(await shouldAutoStartTour("u1")).toBe(true);
  });

  it("does not start when the claim fails, and asks again next time", async () => {
    const { shouldAutoStartTour } = await loadStore();
    claimMyTour.mockRejectedValueOnce(new Error("offline"));
    expect(await shouldAutoStartTour("u1")).toBe(false);
    claimMyTour.mockResolvedValueOnce({ claimed: true });
    expect(await shouldAutoStartTour("u1")).toBe(true);
    expect(claimMyTour).toHaveBeenCalledTimes(2);
  });
});
