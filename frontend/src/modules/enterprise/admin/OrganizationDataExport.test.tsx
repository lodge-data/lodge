import type { ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const controls = vi.hoisted(() => ({
  apiFetch: vi.fn(),
  state: [] as unknown[],
  setters: [] as ReturnType<typeof vi.fn>[],
  index: 0,
}));
// No DOM in this repo: call the component as a function and drive the real
// handlers found in the returned element tree.
vi.mock("react", async (importOriginal) => ({
  ...(await importOriginal<typeof import("react")>()),
  useState: (initial: unknown) => {
    const slot = controls.index++;
    const setter = vi.fn();
    controls.setters[slot] = setter;
    return [
      slot < controls.state.length ? controls.state[slot] : initial,
      setter,
    ];
  },
  useCallback: (callback: unknown) => callback,
  useEffect: () => {},
  useRef: (initial: unknown) => ({ current: initial }),
}));
vi.mock("@/lib/i18n", async (importOriginal) => {
  const { formatBytes } = await import("@/lib/i18n/format");
  const { IntlMessageFormat } = await import("intl-messageformat");
  return {
    ...(await importOriginal<typeof import("@/lib/i18n")>()),
    useI18n: () => ({
      locale: "en",
      t: (text: string, values?: Record<string, string | number>) =>
        String(new IntlMessageFormat(text, "en").format(values)),
      formatDateTime: (value: string) => `at ${value}`,
      formatBytes: (value: number) => formatBytes(value, "en"),
    }),
  };
});
vi.mock("@/api/client", () => ({
  apiFetch: controls.apiFetch,
  BASE_URL: "/api",
}));

import { localizeText } from "@/lib/i18n";
import {
  DATA_EXPORT_PAGE,
  exportPercent,
  exportStatusLabel,
  isActiveExport,
  showDataExport,
  type DataExport,
} from "./dataExport";
import { OrganizationDataExport } from "./OrganizationDataExport";

type Props = {
  children?: unknown;
  disabled?: boolean;
  onClick?: () => Promise<void> | void;
  id?: string;
  role?: string;
  style?: { width?: string };
  "aria-valuenow"?: number;
};

function elements(node: unknown): ReactElement<Props>[] {
  if (Array.isArray(node)) return node.flatMap(elements);
  if (!node || typeof node !== "object" || !("props" in node)) return [];
  const element = node as ReactElement<Props>;
  return [element, ...elements(element.props.children)];
}

function text(node: unknown): string {
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(text).join(" ");
  if (node && typeof node === "object" && "props" in node)
    return text((node as ReactElement<Props>).props.children);
  return "";
}

/** Slots: exports, retention days, busy, error. */
function render(exports: DataExport[], busy: string | null = null) {
  controls.index = 0;
  controls.state = [exports, 7, busy, null];
  const root = OrganizationDataExport();
  return { tree: elements(root), all: text(root) };
}

function buttonNamed(tree: ReactElement<Props>[], label: string) {
  const found = tree.find(
    (item) => item.props.onClick && text(item.props.children).includes(label),
  );
  if (!found) throw new Error(`Missing button: ${label}`);
  return found;
}

function run(overrides: Partial<DataExport> = {}): DataExport {
  return {
    id: "e1",
    status: "completed",
    stage: "Ready to download",
    error: null,
    archive_bytes: 5 * 1024 * 1024,
    table_count: 12,
    row_count: 34567,
    file_count: 8,
    unreadable_count: 0,
    notification: "sent",
    work_units_done: 20,
    work_units_total: 20,
    created_at: "2026-12-01T10:00:00Z",
    completed_at: "2026-12-01T10:05:00Z",
    expires_at: "2026-12-08T10:05:00Z",
    expired_at: null,
    cancel_requested_at: null,
    downloadable: true,
    ...overrides,
  };
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe("export helpers", () => {
  it("reports whole percent only once work is planned", () => {
    expect(
      exportPercent(run({ work_units_done: 1, work_units_total: 3 })),
    ).toBe(33);
    expect(exportPercent(run({ work_units_total: null }))).toBeNull();
  });

  it("calls a finished export past its window expired", () => {
    expect(localizeText(exportStatusLabel(run({ downloadable: false })))).toBe(
      "Expired",
    );
    expect(localizeText(exportStatusLabel(run()))).toBe("Ready");
    expect(isActiveExport(run({ status: "stalled" }))).toBe(true);
    expect(isActiveExport(run())).toBe(false);
  });

  it("scrolls to and focuses the section when it is on the page", () => {
    const section = { scrollIntoView: vi.fn(), focus: vi.fn() };
    const replaceState = vi.fn();
    const assign = vi.fn();
    vi.stubGlobal("document", { getElementById: vi.fn(() => section) });
    vi.stubGlobal("window", {
      history: { replaceState },
      location: { assign },
    });

    showDataExport();

    expect(document.getElementById).toHaveBeenCalledWith("data-export");
    expect(replaceState).toHaveBeenCalledWith(null, "", "#data-export");
    expect(section.scrollIntoView).toHaveBeenCalledWith({ block: "start" });
    expect(section.focus).toHaveBeenCalledWith({ preventScroll: true });
    expect(assign).not.toHaveBeenCalled();
    vi.unstubAllGlobals();
  });

  it("opens the export page when the section is not on this page", () => {
    const assign = vi.fn();
    vi.stubGlobal("document", { getElementById: () => null });
    vi.stubGlobal("window", { location: { assign } });

    showDataExport();

    expect(assign).toHaveBeenCalledWith(DATA_EXPORT_PAGE);
    expect(DATA_EXPORT_PAGE).toBe("/admin/billing-usage#data-export");
    vi.unstubAllGlobals();
  });
});

describe("organization data export section", () => {
  it("anchors the section and starts an export", async () => {
    controls.apiFetch.mockResolvedValue({ exports: [], retention_days: 7 });
    const { tree, all } = render([]);

    expect(tree.some((item) => item.props.id === "data-export")).toBe(true);
    expect(all).toContain("No exports yet.");
    expect(all).toContain(
      "An export can be downloaded for 7 days, or until a newer export finishes.",
    );
    await buttonNamed(tree, "Start export").props.onClick?.();

    expect(controls.apiFetch).toHaveBeenCalledWith("/admin/data-exports", {
      method: "POST",
    });
    expect(controls.apiFetch).toHaveBeenCalledWith("/admin/data-exports");
  });

  it("shows progress and cancels a running export", async () => {
    controls.apiFetch.mockResolvedValue({ exports: [], retention_days: 7 });
    const running = run({
      status: "running",
      stage: "Exporting documents (2,000 rows)",
      work_units_done: 5,
      work_units_total: 20,
      downloadable: false,
      expires_at: null,
    });
    const { tree, all } = render([running]);

    const bar = tree.find((item) => item.props.role === "progressbar");
    expect(bar?.props["aria-valuenow"]).toBe(25);
    expect(all).toContain("Exporting documents (2,000 rows)");
    expect(() => buttonNamed(tree, "Start export")).toThrow();
    await buttonNamed(tree, "Cancel export").props.onClick?.();

    expect(controls.apiFetch).toHaveBeenCalledWith(
      "/admin/data-exports/e1/cancel",
      { method: "POST" },
    );
  });

  it("disables cancel once it has been asked for", () => {
    const { tree } = render([
      run({ status: "running", cancel_requested_at: "2026-12-01T10:01:00Z" }),
    ]);
    expect(buttonNamed(tree, "Cancelling").props.disabled).toBe(true);
  });

  it("downloads through a short-lived link", async () => {
    const assign = vi.fn();
    vi.stubGlobal("window", { location: { assign } });
    controls.apiFetch.mockResolvedValue({
      url: "/api/data-export-downloads/d1.token",
      expires_in_seconds: 300,
    });
    const { tree, all } = render([run({ unreadable_count: 2 })]);

    expect(all).toContain("12 tables, 34,567 rows, 8 files");
    expect(all).toContain("(5.0 MB)");
    expect(all).toContain("2 stored items could not be read");
    await buttonNamed(tree, "Download").props.onClick?.();

    expect(controls.apiFetch).toHaveBeenCalledWith(
      "/admin/data-exports/e1/download-link",
      { method: "POST" },
    );
    expect(assign).toHaveBeenCalledWith("/api/data-export-downloads/d1.token");
    vi.unstubAllGlobals();
  });

  it("counts one of each in the singular", () => {
    const { all } = render([
      run({ table_count: 1, row_count: 1, file_count: 1, unreadable_count: 1 }),
    ]);

    expect(all).toContain("1 table, 1 row, 1 file");
    expect(all).toContain("1 stored item could not be read.");
  });

  it("explains a failure and offers no download for it", () => {
    const { tree, all } = render([
      run({
        status: "failed",
        error: "The export could not be completed.",
        downloadable: false,
        expires_at: null,
      }),
    ]);

    expect(all).toContain("Failed");
    expect(all).toContain("The export could not be completed.");
    expect(() => buttonNamed(tree, "Download")).toThrow();
  });

  it("says when no email could be sent", () => {
    const { all } = render([run({ notification: "unavailable" })]);
    expect(all).toContain("No email was sent");
  });
});
