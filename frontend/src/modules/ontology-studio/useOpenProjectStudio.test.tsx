// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { apiFetch } from "@/api/client";
import { useOpenProjectStudio } from "./useOpenProjectStudio";

vi.mock("@/api/client", () => ({ apiFetch: vi.fn() }));
vi.mock("react-router-dom", () => ({
  useNavigate: () => navigate,
  useSearchParams: () => [new URLSearchParams(search)],
  useLocation: () => ({ pathname }),
}));
const navigate = vi.fn();
let projectId: string | undefined;
let pathname: string;
let search: string;
let openStudio: (type?: string) => void;
let root: Root;
function Harness() {
  openStudio = useOpenProjectStudio(projectId);
  return null;
}
beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  vi.clearAllMocks();
  projectId = "first";
  pathname = "/projects/first/research";
  search = "?conversation=chat-a";
  root = createRoot(document.createElement("div"));
});
afterEach(async () => act(async () => root.unmount()));

it("opens immediately in the current chat without a duplicate metadata preflight", async () => {
  await act(async () => root.render(<Harness />));
  act(() => openStudio("account"));
  expect(apiFetch).not.toHaveBeenCalled();
  expect(navigate).toHaveBeenCalledTimes(1);
  const destination = new URLSearchParams(navigate.mock.calls[0][0].search);
  expect(destination.get("conversation")).toBe("chat-a");
  const page = new URL(destination.get("page")!, "https://lodge.test");
  expect(page.searchParams.get("workspace_id")).toBe("first");
  expect(page.searchParams.get("entity_type")).toBe("account");
  expect(page.searchParams.get("agent")).toBe("closed");
});

it("uses the current project and chat after navigation without a delayed old launch", async () => {
  await act(async () => root.render(<Harness />));
  projectId = "second";
  pathname = "/projects/second/research";
  search = "?conversation=chat-b";
  await act(async () => root.render(<Harness />));
  act(() => openStudio());
  const destination = new URLSearchParams(navigate.mock.calls[0][0].search);
  const page = new URL(destination.get("page")!, "https://lodge.test");
  expect(destination.get("conversation")).toBe("chat-b");
  expect(page.pathname).toBe("/projects/second/research");
  expect(page.searchParams.get("workspace_id")).toBe("second");
  expect(apiFetch).not.toHaveBeenCalled();
});

it("keeps an explicit new-chat request and does nothing without a project", async () => {
  pathname = "/projects/first/workspace";
  search = "?new=1";
  await act(async () => root.render(<Harness />));
  act(() => openStudio());
  expect(navigate.mock.calls[0][0]).toContain("new=1");
  projectId = undefined;
  await act(async () => root.render(<Harness />));
  act(() => openStudio());
  expect(navigate).toHaveBeenCalledTimes(1);
  expect(apiFetch).not.toHaveBeenCalled();
});
