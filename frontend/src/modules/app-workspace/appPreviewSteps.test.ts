// @vitest-environment jsdom
import { readFileSync } from "node:fs";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { AppPreviewStep } from "./appPreviewProtocol";

/** The agent uses the app it built: the real host script performs its steps. */

const HOST_SCRIPT = readFileSync("public/app-preview-host.html", "utf8").match(
  /<script id="lodge-app-preview-bootstrap">([\s\S]*?)<\/script>/,
)?.[1];
if (!HOST_SCRIPT) throw new Error("The preview host has no bootstrap.");

const NONCE = "preview-nonce-1234567890";

interface Report {
  steps: { step: string; ok: boolean; problem?: string }[];
  rendered: { controls: string[] };
}

async function use(steps: AppPreviewStep[]): Promise<Report> {
  const port = {
    close: vi.fn(),
    onmessage: null as ((event: { data: unknown }) => void) | null,
    postMessage: vi.fn(),
    start: vi.fn(),
  };
  window.location.hash = `#${NONCE}`;
  // The app itself is the markup each test draws, so there is no code to import.
  new Function((HOST_SCRIPT as string).replace("await import(url)", "await null"))();
  const connect = new Event("message");
  Object.assign(connect, {
    data: { type: "lodge-app-preview-connect", nonce: NONCE },
    ports: [port],
    source: window.parent,
  });
  window.dispatchEvent(connect);
  port.onmessage?.({ data: { type: "run", javascript: "", css: "", steps } });
  await vi.advanceTimersByTimeAsync(15_000);
  const report = port.postMessage.mock.calls
    .map(([message]) => message as Report & { type: string })
    .find((message) => message.type === "preview-diagnostics");
  if (!report) throw new Error("The host sent no report.");
  return report;
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.spyOn(window, "postMessage").mockImplementation(() => {});
  // jsdom lays nothing out, so give everything a size and its text.
  vi.spyOn(Element.prototype, "getBoundingClientRect").mockReturnValue({
    left: 0, top: 0, width: 10, height: 10,
  } as DOMRect);
  Object.defineProperty(HTMLElement.prototype, "innerText", {
    configurable: true,
    get(this: HTMLElement) { return this.textContent; },
  });
  Element.prototype.scrollIntoView = vi.fn();
  vi.stubGlobal("PointerEvent", MouseEvent);
  vi.stubGlobal("requestAnimationFrame", (run: () => void) => run());
  vi.stubGlobal("Image", class {
    onerror: (() => void) | null = null;
    set src(_: string) { queueMicrotask(() => this.onerror?.()); }
  });
  URL.createObjectURL = () => "data:text/javascript,";
  URL.revokeObjectURL = () => {};
});

afterEach(() => {
  document.body.innerHTML = "";
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

it("clicks, types and chooses by the words on the screen", async () => {
  document.body.innerHTML = `<div id="root"><button>Rosters</button>
    <input placeholder="Search athletes">
    <select aria-label="Season"><option>2024-25</option><option>2023-24</option></select></div>`;
  const clicked = vi.fn();
  document.querySelector("button")?.addEventListener("click", clicked);

  const report = await use([
    { do: "click", on: "rosters" },
    { do: "type", on: "Search athletes", text: "aliv" },
    { do: "choose", on: "Season", text: "2023-24" },
  ]);

  expect(report.steps.map((step) => step.ok)).toEqual([true, true, true]);
  expect(clicked).toHaveBeenCalledTimes(1);
  expect(document.querySelector("input")?.value).toBe("aliv");
  expect(document.querySelector("select")?.value).toBe("2023-24");
  expect(report.rendered.controls).toEqual(["Rosters", "Search athletes", "Season"]);
});

it("stops at a step it cannot do and says what is on the screen", async () => {
  document.body.innerHTML = `<div id="root"><button>Rosters</button><button>Archive</button></div>`;

  const missing = await use([{ do: "click", on: "Photos" }, { do: "click", on: "Rosters" }]);
  expect(missing.steps).toEqual([
    {
      step: "click: Photos",
      ok: false,
      problem: 'Nothing on this screen is called "Photos". It shows: Rosters | Archive',
    },
  ]);
});

it("says a control is disabled", async () => {
  document.body.innerHTML = `<div id="root"><button disabled>Archive</button></div>`;

  const report = await use([{ do: "click", on: "Archive" }]);

  expect(report.steps[0]).toMatchObject({ ok: false, problem: '"Archive" is disabled.' });
});
