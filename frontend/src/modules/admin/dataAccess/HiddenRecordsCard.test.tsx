// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import type { WaitingSheets } from "./hiddenRecords";

const state = vi.hoisted(() => ({
  canRead: true,
  data: null as WaitingSheets | null,
  error: null as string | null,
}));

vi.mock("@/hooks/useAdminAccess", () => ({
  useAdminCan: () => ({ can: () => state.canRead }),
}));
vi.mock("@/hooks/usePolledFetch", () => ({
  usePolledFetch: () => ({
    data: state.data,
    error: state.error,
    reload: () => {},
  }),
}));

const api = vi.hoisted(() => ({ accessRequest: vi.fn() }));
vi.mock("./api", async (original) => ({
  ...(await original<typeof import("./api")>()),
  accessRequest: api.accessRequest,
}));

const { HiddenRecordsCard } = await import("./HiddenRecordsCard");

const WAITING: WaitingSheets = {
  hidden: 3,
  checking: 0,
  sheets: [
    {
      key: "sheet-1",
      mapping_id: "map-1",
      name: "Acme Staff Access",
      makes: "person",
      records: 3,
      state: "needs_confirmation",
      can_confirm: true,
      edited_in_lodge: false,
      updates_paused: false,
      types: [{ type: "person", records: 3 }],
      rules: [
        {
          id: "r1",
          name: "Access tier from sheet",
          records: 3,
          state: "needs_confirmation",
          can_confirm: true,
        },
      ],
      held: [
        {
          kind: "entity",
          id: "e1",
          type: "person",
          name: "Corin Walden",
          added_at: null,
          changed_at: null,
          linked: [],
          linked_total: 0,
        },
      ],
    },
  ],
};

function render(mode?: "inline" | "link") {
  return renderToStaticMarkup(
    <MemoryRouter>
      <HiddenRecordsCard projectId="proj-1" mode={mode} />
    </MemoryRouter>,
  );
}

describe("HiddenRecordsCard", () => {
  it("links to Access Control without inline confirm controls in link mode", () => {
    state.canRead = true;
    state.data = WAITING;
    state.error = null;

    const html = render("link");

    expect(html).toContain('data-mode="link"');
    expect(html).toContain("3 records are hidden right now");
    expect(html).toContain("Review in Access");
    expect(html).toContain(
      'href="/admin/access-control?project=proj-1&amp;tab=changes"',
    );
    expect(html).not.toContain("Show them");
    expect(html).not.toContain("Corin Walden");
  });

  it("renders inline confirmation controls in default inline mode for Access Control", () => {
    state.canRead = true;
    state.data = WAITING;
    state.error = null;

    const html = render();

    expect(html).toContain('data-mode="inline"');
    expect(html).toContain("Corin Walden and 2 more");
    expect(html).toContain("From the sheet Acme Staff Access");
    expect(html).toContain("Show them");
    expect(html).not.toContain("Review in Access");
  });

  it("renders nothing in link mode when no sheets are waiting", () => {
    state.canRead = true;
    state.data = { hidden: 0, checking: 0, sheets: [] };
    state.error = "Transient network error";

    expect(render("link")).toBe("");
  });

  const sheet = WAITING.sheets[0]!;
  const quiet = (key: string, more = {}) => ({
    ...sheet,
    key,
    name: `Sheet ${key}`,
    records: 0,
    types: [],
    held: [],
    ...more,
  });

  it("asks once for a sheet that lapsed before it hid anything", () => {
    state.data = { ...WAITING, hidden: 0, sheets: [quiet("a")] };
    const html = render();
    expect(html).toContain("1 sheet needs a one-time OK");
    expect(html).toContain("Nothing is hidden.");
    expect(html).toContain("OK it");
    expect(html).not.toContain("Show them");
  });

  it("folds the sheets that hide nothing into one line under the ones that do", () => {
    state.data = {
      ...WAITING,
      sheets: [quiet("a"), quiet("b"), quiet("c", { can_confirm: false }), sheet],
    };
    const html = render();
    expect(html).toContain("OK all 2");
    expect(html).not.toContain("Sheet a");
    expect(html.match(/hidden-sheet-row/g)).toHaveLength(1);
    expect(html.indexOf("Corin Walden")).toBeLessThan(html.indexOf("OK all 2"));
  });

  it("shows a sheet that makes two kinds of record as one row", () => {
    state.data = {
      ...WAITING,
      sheets: [sheet, { ...sheet, key: "sheet-2", makes: "athlete_record" }],
    };
    const html = render();
    expect(html.match(/hidden-sheet-row/g)).toHaveLength(1);
    expect(html.match(/Corin Walden/g)).toHaveLength(1);
  });

  it("says a confirmed sheet needs nothing more", () => {
    state.data = {
      ...WAITING,
      sheets: [quiet("a", { state: "releasing" }), { ...sheet, state: "confirming" }],
    };
    const html = render();
    expect(html).toContain("Saved. Showing up in a few minutes");
    expect(html).toContain("Nothing for you to do.");
    expect(html).not.toContain("OK ");
    expect(html).not.toContain("Show them");
  });

  it("saves every quiet sheet in one press and counts as it goes", async () => {
    Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
    state.data = { ...WAITING, hidden: 0, sheets: [quiet("a"), quiet("b")] };
    const answers: (() => void)[] = [];
    api.accessRequest.mockImplementation(
      () =>
        new Promise((resolve) =>
          answers.push(() =>
            resolve({ confirmed: 1, not_allowed: [], failed: [] }),
          ),
        ),
    );
    const host = document.createElement("div");
    const root = createRoot(host);
    await act(async () =>
      root.render(
        <MemoryRouter>
          <HiddenRecordsCard projectId="p1" />
        </MemoryRouter>,
      ),
    );
    const press = [...host.querySelectorAll("button")].find((item) =>
      item.textContent?.startsWith("OK all"),
    )!;
    await act(async () => press.click());
    expect(press.textContent).toBe("Saving 1 of 2");
    expect(press.disabled).toBe(true);
    await act(async () => answers[0]!());
    expect(press.textContent).toBe("Saving 2 of 2");
    await act(async () => answers[1]!());
    expect(host.textContent).toContain("Nothing for you to do.");
    expect(api.accessRequest.mock.calls.map((call) => call[1])).toEqual([
      "/waiting-sheets/a/confirm",
      "/waiting-sheets/b/confirm",
    ]);
    await act(async () => root.unmount());
  });
});
