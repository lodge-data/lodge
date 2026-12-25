// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from "vitest";
import { toast } from "sonner";
import { warnNotApplied } from "./notAppliedToast";

vi.mock("sonner", () => ({ toast: { info: vi.fn(), warning: vi.fn() } }));

const runWith = (notApplied: unknown) => ({
  id: "run-1",
  status: "succeeded",
  result: { not_applied: notApplied },
});

describe("warnNotApplied", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("names the fields a hand edit kept, once each", () => {
    warnNotApplied(
      runWith([
        { entity_id: "a", property: "amount", reason: "hand_edit" },
        { entity_id: "b", property: "amount", reason: "hand_edit" },
        { entity_id: "a", property: "status", reason: "hand_edit" },
      ]),
    );

    expect(toast.warning).toHaveBeenCalledOnce();
    expect(vi.mocked(toast.warning).mock.calls[0][0]).toBe(
      "Not changed: amount, status",
    );
    expect(toast.info).not.toHaveBeenCalled();
  });

  it("says a dated value went to the history only", () => {
    warnNotApplied(runWith([{ property: "rate", reason: "not_current" }]));

    expect(vi.mocked(toast.info).mock.calls[0][0]).toBe(
      "Added to history only: rate",
    );
    expect(toast.warning).not.toHaveBeenCalled();
  });

  it("returns the run and stays silent when every value was applied", () => {
    const run = { id: "run-1", status: "succeeded", result: {} };

    expect(warnNotApplied(run)).toBe(run);
    warnNotApplied(null);
    warnNotApplied(runWith("withheld"));
    expect(toast.warning).not.toHaveBeenCalled();
    expect(toast.info).not.toHaveBeenCalled();
  });
});
