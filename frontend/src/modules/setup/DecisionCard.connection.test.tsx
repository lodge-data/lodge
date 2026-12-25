// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, describe, expect, it, vi } from "vitest";

import { DecisionCard } from "./DecisionCard";
import type { InputRequest } from "./api";

const api = vi.hoisted(() => ({ answer: vi.fn() }));
vi.mock("./api", () => ({
  answerInputRequest: api.answer,
  dismissInputRequest: vi.fn(),
}));
vi.mock("@/hooks/useAdminAccess", () => ({
  useAdminCan: () => ({ can: () => true }),
}));
vi.mock("@/modules/connections/ConnectCard", () => ({
  ConnectCard: ({ onConnected, requireBackground }: {
    onConnected: (id: string) => void;
    requireBackground: boolean;
  }) => (
    <button onClick={() => onConnected("connection-1")}>
      {requireBackground ? "Connect for refresh" : "Connect"}
    </button>
  ),
}));

const request: InputRequest = {
  id: "request-1",
  project_id: "project-1",
  engagement_id: null,
  kind: "connect",
  title: "Connect stats",
  body: "",
  options: [],
  default_value: null,
  connector_type: "http_dataset",
  payload: { require_background: true },
  status: "pending",
  answer: null,
  requested_by_user_id: null,
  requested_via: "mcp",
  created_at: "2026-10-26T00:00:00Z",
  answered_at: null,
};

afterEach(() => {
  window.sessionStorage.clear();
  api.answer.mockReset();
});

describe("connection card recovery", () => {
  it("retries the same connection after an interrupted answer and reload", async () => {
    (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean })
      .IS_REACT_ACT_ENVIRONMENT = true;
    const container = document.createElement("div");
    document.body.appendChild(container);
    const resolved = vi.fn();
    const card = () => (
      <DecisionCard projectId="project-1" request={request} highlighted={false}
        seatsLeft={null} canAnswer onResolved={resolved} />
    );
    api.answer.mockRejectedValueOnce(new Error("Connection interrupted"));
    let root = createRoot(container);
    await act(async () => root.render(card()));
    expect(container.textContent).toContain("Connect for refresh");
    await act(async () => container.querySelector("button")!.click());
    expect(container.textContent).toContain("Connection interrupted");
    expect(api.answer).toHaveBeenCalledWith("project-1", "request-1", {
      connected: true, connector_type: "http_dataset", connector_id: "connection-1",
    });
    await act(async () => root.unmount());

    root = createRoot(container);
    await act(async () => root.render(card()));
    api.answer.mockResolvedValueOnce({ ...request, status: "answered" });
    const retry = [...container.querySelectorAll("button")].find(
      (button) => button.textContent === "Finish connecting",
    );
    expect(retry).toBeDefined();
    await act(async () => retry!.click());
    expect(api.answer).toHaveBeenCalledTimes(2);
    expect(resolved).toHaveBeenCalledOnce();
    expect(window.sessionStorage.length).toBe(0);
    await act(async () => root.unmount());
    container.remove();
  });
});
