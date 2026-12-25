// @vitest-environment jsdom
import { act, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";
import { LibraryToolbar } from "./LibraryToolbar";

vi.mock("@/lib/i18n", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/i18n")>()),
  useI18n: () => ({ t: (value: string) => value }),
}));

const hosts: HTMLElement[] = [];
afterEach(() => { for (const host of hosts.splice(0)) host.remove(); });

async function render(onUpload?: () => void, viewActions?: ReactNode) {
  const host = document.createElement("div");
  document.body.append(host); hosts.push(host);
  const root = createRoot(host);
  await act(async () => root.render(<MemoryRouter><LibraryToolbar
    folder={null} view="folder" search="" searching={false} onSearch={() => {}}
    grid={false} onGrid={() => {}} treeOpen onTree={() => {}} details={false} onDetails={() => {}}
    onNavigate={() => {}} onDrop={() => {}} newMenu={<span>New workspace</span>}
    canWrite={false} onUpload={onUpload} jobs={null} overflow={null} viewActions={viewActions}
  /></MemoryRouter>));
  return host;
}

it("opens file selection without exposing the broader creation menu", async () => {
  const upload = vi.fn();
  const host = await render(upload);
  const button = host.querySelector<HTMLButtonElement>('button[aria-label="Upload files"]');
  expect(button).not.toBeNull();
  expect(host.textContent).not.toContain("New workspace");
  await act(async () => button!.click());
  expect(upload).toHaveBeenCalledOnce();
});

it("does not offer uploading without an authorized upload action", async () => {
  const host = await render();
  expect(host.querySelector('button[aria-label="Upload files"]')).toBeNull();
});

it("shows the current view's own controls in the toolbar", async () => {
  const host = await render(undefined, <button type="button">Publish as app template</button>);
  const toolbar = host.querySelector('[aria-label="Library controls"]');
  expect(toolbar?.textContent).toContain("Publish as app template");
});
