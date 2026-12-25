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
    expect(html).not.toContain("Confirm and show them");
    expect(html).not.toContain("held-record-list");
  });

  it("renders inline confirmation controls in default inline mode for Access Control", () => {
    state.canRead = true;
    state.data = WAITING;
    state.error = null;

    const html = render();

    expect(html).toContain('data-mode="inline"');
    expect(html).toContain("Confirm and show them");
    expect(html).toContain("held-record-list");
    expect(html).not.toContain("Review in Access");
  });

  it("renders nothing in link mode when no sheets are waiting", () => {
    state.canRead = true;
    state.data = { hidden: 0, checking: 0, sheets: [] };
    state.error = "Transient network error";

    expect(render("link")).toBe("");
  });

  it("asks once for a sheet that lapsed before it hid anything", () => {
    const sheet = WAITING.sheets[0]!;
    state.data = {
      ...WAITING,
      hidden: 0,
      sheets: [
        {
          ...sheet,
          records: 0,
          types: [],
          held: [],
          rules: sheet.rules.map((rule) => ({ ...rule, records: 0 })),
        },
      ],
    };
    const html = renderToStaticMarkup(
      <MemoryRouter>
        <HiddenRecordsCard projectId="p1" />
      </MemoryRouter>,
    );
    expect(html).toContain("Sheet updates are waiting for confirmation");
    expect(html).toContain("Nothing hidden yet");
    expect(html).toContain("Confirm this sheet");
    expect(html).not.toContain("Confirm and show them");
  });

  it("offers one button for sheets that hid nothing, and leaves the rest", () => {
    const sheet = WAITING.sheets[0]!;
    const quiet = (key: string, more = {}) => ({
      ...sheet,
      key,
      records: 0,
      types: [],
      held: [],
      ...more,
    });
    const show = (sheets: WaitingSheets["sheets"]) => {
      state.data = { ...WAITING, sheets };
      return render();
    };
    expect(
      show([quiet("a"), quiet("b"), quiet("c", { can_confirm: false }), sheet]),
    ).toContain("Confirm all 2");
    expect(show([quiet("a"), sheet])).not.toContain("Confirm all");
  });
});
