import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { apiFetch } from "@/api/client";

import { PropertyProvenanceButton } from "./PropertyProvenanceButton";
import type { PropertyProvenanceResponse } from "./types";

const state = vi.hoisted(() => ({
  values: [] as unknown[],
  setters: [] as ReturnType<typeof vi.fn>[],
  index: 0,
}));
vi.mock("react", async (importOriginal) => ({
  ...(await importOriginal<typeof import("react")>()),
  useState: () => {
    const index = state.index++;
    return [state.values[index], (state.setters[index] ??= vi.fn())];
  },
  useCallback: <T,>(callback: T) => callback,
}));
vi.mock("@/api/client", () => ({ apiFetch: vi.fn() }));
vi.mock("@/lib/i18n", () => ({
  useI18n: () => ({ t: (value: string) => value }),
  defineSourceText: (value: string) => value,
  defineText: (value: string) => value,
  getActiveLocale: () => "en-US",
}));

const page: PropertyProvenanceResponse = {
  property_name: "score",
  records: [],
  pagination: { limit: 50, has_more: true, next_cursor: "next" },
};

describe("PropertyProvenanceButton page errors", () => {
  beforeEach(() => {
    state.index = 0;
    state.setters = [];
    vi.mocked(apiFetch).mockReset();
  });

  it("accepts the API's first page when its aggregate summary is unavailable", async () => {
    state.values = [false, false, false, null, null, null, [], 0];
    vi.mocked(apiFetch).mockResolvedValue(page);
    const component = PropertyProvenanceButton({
      entityId: "entity",
      propertyName: "score",
    });
    await component.props.children[0].props.onClick();
    expect(state.setters[4]).toHaveBeenCalledWith(page);
    expect(state.setters[5]).toHaveBeenCalledWith(page);
    expect(state.setters[3]).toHaveBeenCalledExactlyOnceWith(null);
  });

  it("does not misrepresent the page size as a total when the summary is unavailable", () => {
    state.values = [true, false, false, null, page, page, [null, "page2"], 1];
    const html = renderToStaticMarkup(
      <PropertyProvenanceButton entityId="entity" propertyName="score" />,
    );
    expect(html).toContain("Sources");
    expect(html).not.toContain("{count, plural");
  });

  it("keeps the current page and retry navigation when a page request fails", () => {
    state.values = [
      true,
      false,
      false,
      "Request failed",
      page,
      page,
      [null, "page2"],
      1,
    ];
    const html = renderToStaticMarkup(
      <PropertyProvenanceButton entityId="entity" propertyName="score" />,
    );
    expect(html).toContain("Request failed");
    expect(html).toContain("Previous");
    expect(html).toContain("Next");
    expect(html).not.toContain("disabled=");
  });

  it("does not invent evidence or navigation when the first request fails", () => {
    state.values = [true, false, false, "Request failed", null, null, [], 0];
    const html = renderToStaticMarkup(
      <PropertyProvenanceButton entityId="entity" propertyName="score" />,
    );
    expect(html).toContain("Request failed");
    expect(html).not.toContain("Previous");
    expect(html).not.toContain("Next");
  });
});
