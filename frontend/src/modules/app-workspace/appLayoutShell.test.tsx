// @vitest-environment jsdom
import { act, useState } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it } from "vitest";

import { AppShell, type AppShellSection } from "./appLayoutShell";

function Icon({ size }: { size?: number }) {
  return <svg data-testid="icon" data-size={size} />;
}

const sections: AppShellSection[] = [
  { id: "overview", label: "Overview", icon: Icon },
  { id: "pains", label: "Pain points", icon: Icon, count: 1283, group: "Findings" },
  { id: "patterns", label: "Patterns", icon: Icon, group: "Findings" },
  { id: "interviews", label: "Interviews", icon: <span data-testid="element-icon" />, count: 0, group: "Research" },
];

let container: HTMLDivElement;
let root: Root;
let width = 1200;

beforeEach(() => {
  width = 1200;
  HTMLElement.prototype.getBoundingClientRect = function rect() {
    return { width, height: 30, top: 10, left: 0, right: width, bottom: 40, x: 0, y: 10, toJSON: () => ({}) } as DOMRect;
  };
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
});

function Harness({ toolbar }: { toolbar?: React.ReactNode }) {
  const [value, setValue] = useState("overview");
  return (
    <AppShell title="Discovery" icon={Icon} sections={sections} value={value} onChange={setValue} toolbar={toolbar}>
      <p data-testid="content">{value}</p>
    </AppShell>
  );
}

function items() {
  return Array.from(container.querySelectorAll<HTMLButtonElement>(".lodge-shell__item"));
}

it("renders every section with its icon, group label, and real count", () => {
  act(() => root.render(<Harness toolbar={<button type="button">Reload</button>} />));
  const labels = items().map((item) => item.textContent);
  expect(labels).toEqual(["Overview", "Pain points1,283", "Patterns", "Interviews0"]);
  expect(Array.from(container.querySelectorAll(".lodge-shell__group")).map((g) => g.textContent)).toEqual([
    "Findings",
    "Research",
  ]);
  expect(container.querySelector('[data-testid="icon"]')?.getAttribute("data-size")).toBe("16");
  expect(container.querySelector('[data-testid="element-icon"]')).not.toBeNull();
  expect(container.querySelector("h1")?.textContent).toBe("Overview");
  expect(container.querySelector(".lodge-shell__tools")?.textContent).toBe("Reload");
  expect(container.querySelector("nav")?.getAttribute("aria-label")).toBe("Discovery");
});

it("switches sections, marks the active item, and follows it in the heading", () => {
  act(() => root.render(<Harness />));
  act(() => items()[1].click());
  expect(container.querySelector('[data-testid="content"]')?.textContent).toBe("pains");
  expect(items()[1].getAttribute("aria-current")).toBe("page");
  expect(items()[0].getAttribute("aria-current")).toBeNull();
  expect(container.querySelector("h1")?.textContent).toBe("Pain points");
});

it("moves focus between sections with the arrow keys", () => {
  act(() => root.render(<Harness />));
  items()[0].focus();
  const list = container.querySelector(".lodge-shell__list") as HTMLElement;
  act(() => {
    list.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowUp", bubbles: true }));
  });
  expect(document.activeElement).toBe(items()[3]);
  act(() => {
    list.dispatchEvent(new KeyboardEvent("keydown", { key: "Home", bubbles: true }));
  });
  expect(document.activeElement).toBe(items()[0]);
});

it("starts as an icon rail on a narrow frame, names each item, and expands on request", () => {
  width = 700;
  act(() => root.render(<Harness />));
  const shell = container.querySelector(".lodge-shell") as HTMLElement;
  expect(shell.dataset.rail).toBe("true");
  expect(container.querySelector(".lodge-shell__label")).toBeNull();
  expect(items()[1].getAttribute("aria-label")).toBe("Pain points, 1,283");
  expect(container.querySelectorAll(".lodge-shell__divider")).toHaveLength(2);

  act(() => {
    items()[1].dispatchEvent(new MouseEvent("mouseover", { bubbles: true }));
  });
  expect(container.querySelector('[role="tooltip"]')?.textContent).toBe("Pain points, 1,283");

  const toggle = container.querySelector(".lodge-shell__toggle") as HTMLButtonElement;
  expect(toggle.getAttribute("aria-label")).toBe("Expand sidebar");
  act(() => toggle.click());
  expect(shell.dataset.rail).toBe("false");
  expect(container.querySelector('[role="tooltip"]')).toBeNull();
  expect(items()[1].getAttribute("aria-label")).toBeNull();
});

it("collapses a wide sidebar on request", () => {
  act(() => root.render(<Harness />));
  const toggle = container.querySelector(".lodge-shell__toggle") as HTMLButtonElement;
  expect(toggle.getAttribute("aria-label")).toBe("Collapse sidebar");
  act(() => toggle.click());
  expect((container.querySelector(".lodge-shell") as HTMLElement).dataset.rail).toBe("true");
});

it("marks an alert count in the sidebar and the rail, and names it for screen readers", () => {
  const alerting: AppShellSection[] = [
    { id: "overview", label: "Overview", icon: Icon },
    { id: "queue", label: "Queue", icon: Icon, count: 3, alert: true },
    { id: "quiet", label: "Quiet", icon: Icon, alert: true },
  ];
  act(() =>
    root.render(
      <AppShell title="Ops" sections={alerting} value="overview" onChange={() => undefined}>
        <p />
      </AppShell>,
    ),
  );
  const count = container.querySelector(".lodge-shell__count");
  expect(count?.getAttribute("data-alert")).toBe("true");
  expect(items()[2].getAttribute("data-alert")).toBeNull();

  width = 700;
  act(() => window.dispatchEvent(new Event("resize")));
  act(() =>
    root.render(
      <AppShell title="Ops" sections={alerting} value="overview" onChange={() => undefined} railBelow={2000}>
        <p />
      </AppShell>,
    ),
  );
  expect(items()[1].getAttribute("data-alert")).toBe("true");
  expect(items()[1].getAttribute("aria-label")).toBe("Queue, 3, needs attention");
});

it("hides the heading when sections draw their own title, keeping the toolbar", () => {
  act(() =>
    root.render(
      <AppShell
        title="Ops"
        sections={sections}
        value="overview"
        onChange={() => undefined}
        heading={false}
        toolbar={<button type="button">Refresh</button>}
      >
        <p />
      </AppShell>,
    ),
  );
  expect(container.querySelector("h1")).toBeNull();
  expect(container.querySelector(".lodge-shell__tools")?.textContent).toBe("Refresh");
});

it("drops the header bar entirely when there is no heading and no toolbar", () => {
  act(() =>
    root.render(
      <AppShell title="Ops" sections={sections} value="overview" onChange={() => undefined} heading={false}>
        <p />
      </AppShell>,
    ),
  );
  expect(container.querySelector(".lodge-shell__bar")).toBeNull();
  expect(container.querySelector("main.lodge-shell__content")).not.toBeNull();
});
