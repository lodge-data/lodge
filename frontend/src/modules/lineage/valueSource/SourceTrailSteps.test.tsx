// @vitest-environment jsdom
import { act, createElement } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, describe, expect, it } from "vitest";
import { TrailEndNote } from "./SourceTrailSteps";
import type { TrailEnd } from "./trailModel";

let root: Root | null = null;
let host: HTMLDivElement | null = null;

function render(end: TrailEnd, held: ReadonlySet<string>): string {
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  act(() => {
    root?.render(
      createElement(TrailEndNote, {
        end,
        origin: null,
        onOpen: () => undefined,
        onLoadMore: () => undefined,
        loadingMore: false,
        held,
      }),
    );
  });
  return host.textContent ?? "";
}

afterEach(() => {
  act(() => root?.unmount());
  host?.remove();
  root = null;
  host = null;
});

const unreadable: TrailEnd = {
  kind: "error",
  message: "Table not found",
  missing: true,
  tableId: "t1",
};

describe("TrailEndNote", () => {
  it("says a held table is waiting for a confirmation, and where to give it", () => {
    const text = render(unreadable, new Set(["t1"]));
    expect(text).toContain(
      "hidden until someone confirms a change to the sheet",
    );
    expect(text).toContain("project's Home page");
  });

  it("distinguishes restricted input rows from rows with no recorded ID", () => {
    const text = render({ kind: "no_named_rows", unnamed: 0, withheld: 2 }, new Set());
    expect(text).toContain("The source rows are in tables you cannot open.");
    expect(text).not.toContain("no id");
  });

  it("does not claim a table it cannot open was removed", () => {
    const text = render(unreadable, new Set());
    expect(text).toContain(
      "It may have been removed, or you may not have access to it.",
    );
    expect(text).not.toContain("no longer kept");
  });
});
