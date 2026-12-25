// @vitest-environment jsdom
import { expect, it, vi } from "vitest";

import { mount } from "@/components/ui/__tests__/mount";
import { ErrorBoundary } from "./ErrorBoundary";

it("shows recovery without exposing an exception's internal path", async () => {
  const log = vi.spyOn(console, "error").mockImplementation(() => {});
  function Broken(): never {
    throw new Error('File "/app/backend/internal.py" failed');
  }
  try {
    const { host } = await mount(<ErrorBoundary><Broken /></ErrorBoundary>);
    expect(host.textContent).toContain("Something went wrong");
    expect(host.textContent).toContain("Try again");
    expect(host.textContent).not.toContain("/app/backend/internal.py");
    expect(log).toHaveBeenCalled();
  } finally {
    log.mockRestore();
  }
});
