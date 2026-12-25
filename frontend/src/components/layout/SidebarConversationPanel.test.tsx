// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { SidebarConversationPanelWithProvider } from "./SidebarConversationPanel";

const api = vi.hoisted(() => vi.fn());
vi.mock("@/api/client", () => ({ apiFetch: api }));
vi.mock("@/hooks/useActiveProject", () => ({ useActiveProject: () => ({ activeProjectId: "project-a" }) }));
vi.mock("@/providers/ConfirmProvider", () => ({ useConfirm: () => vi.fn() }));
vi.mock("@/components/BrandedLogo", () => ({ BrandedLogo: () => null }));
vi.mock("./SidebarConversations", () => ({ ConversationSection: ({ items }: { items: { id: string; title: string }[] }) => <>{items.map((row) => <p key={row.id}>{row.title}</p>)}</> }));

const host = document.createElement("div");
const root = createRoot(host);
beforeEach(() => vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true));
afterEach(async () => { await act(async () => root.render(null)); api.mockReset(); vi.unstubAllGlobals(); });

it.each(["Chats service unavailable", ""])("shows a failed chat load (%s) and retries the existing provider request", async (message) => {
  api.mockRejectedValueOnce(new Error(message));
  await act(async () => root.render(<MemoryRouter><SidebarConversationPanelWithProvider initialLoad="eager" /></MemoryRouter>));
  expect(host.querySelector('[role="alert"]')?.textContent).toBe(message || "Could not load chats");
  expect(host.textContent).not.toContain("Loading chats");
  api.mockResolvedValueOnce([{ id: "chat-a", title: "Recovered chat", updated_at: "2026-01-01" }]);
  const retry = [...host.querySelectorAll("button")].find((button) => button.textContent === "Retry")!;
  await act(async () => retry.click());
  expect(api).toHaveBeenCalledTimes(2);
  expect(host.textContent).toContain("Recovered chat");
  expect(host.querySelector('[role="alert"]')).toBeNull();
});

it("holds the loaded list's header while chats load, then fills the rows in", async () => {
  let resolve!: (rows: unknown) => void;
  api.mockReturnValueOnce(new Promise((done) => { resolve = done; }));
  await act(async () => root.render(<MemoryRouter><SidebarConversationPanelWithProvider initialLoad="eager" /></MemoryRouter>));
  expect(host.querySelector('[role="status"]')?.getAttribute("aria-label")).toBe("Loading chats");
  expect(host.textContent).toContain("Chats");
  await act(async () => resolve([{ id: "chat-a", title: "First chat", updated_at: "2026-01-01" }]));
  expect(host.querySelector('[role="status"]')).toBeNull();
  expect(host.textContent).toContain("Chats");
  expect(host.textContent).toContain("First chat");
});
