import { describe, expect, it, vi } from "vitest";
import { isValidElement, type ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";

vi.mock("react-router-dom", () => ({
  Link: ({ children, to }: { children: ReactNode; to: string }) => (
    <a href={to}>{children}</a>
  ),
  useNavigate: () => vi.fn(),
}));

import { PipelinesUsingConnection, WaitingEvents } from "./PipelinesUsingConnection";
import type { ProjectConnection } from "../useProjectConnections";

function findButton(node: ReactNode, label: string): { props: { onClick: () => void } } {
  const stack: ReactNode[] = [node];
  while (stack.length) {
    const current = stack.pop();
    if (Array.isArray(current)) {
      stack.push(...current);
      continue;
    }
    if (!isValidElement<{ children?: ReactNode; onClick?: () => void }>(current)) continue;
    if (current.props.onClick && current.props.children === label) {
      return current as unknown as { props: { onClick: () => void } };
    }
    stack.push(current.props.children);
  }
  throw new Error(`No button labelled ${label}`);
}

function usedBy(props: Partial<Parameters<typeof PipelinesUsingConnection>[0]>) {
  const onCreate = vi.fn();
  const onRetry = vi.fn();
  const element = PipelinesUsingConnection({
    pipelines: null,
    error: null,
    projectId: "p1",
    onCreate,
    onRetry,
    ...props,
  });
  return { markup: renderToStaticMarkup(element), element, onCreate, onRetry };
}

const SOURCE: ProjectConnection = {
  id: "c1",
  account_id: null,
  connector_type: "paperless_parts",
  display_name: "Paperless",
  status: "active",
  consecutive_failures: 0,
  last_error_kind: null,
  last_sync_at: null,
};

function waiting(source: Partial<ProjectConnection>) {
  const onCreate = vi.fn();
  const element = WaitingEvents({ source: { ...SOURCE, ...source }, projectId: "p1", onCreate });
  return { markup: element ? renderToStaticMarkup(element) : "", element, onCreate };
}

describe("PipelinesUsingConnection", () => {
  it("links each pipeline that uses the connection and marks paused ones", () => {
    const { markup } = usedBy({
      pipelines: [
        { id: "d1", name: "Inbox to tables", triggers_enabled: true },
        { id: "d2", name: "Weekly backfill", triggers_enabled: false },
      ],
    });
    expect(markup).toContain("Used by");
    expect(markup).toContain("Inbox to tables");
    expect(markup).toContain("workspace_id=d1");
    expect(markup).toContain("Paused");
    expect(markup).not.toContain("No pipeline uses this connection yet.");
  });

  it("says plainly when no pipeline uses it and offers to create one", () => {
    const { markup, element, onCreate } = usedBy({ pipelines: [] });
    expect(markup).toContain("No pipeline uses this connection yet.");
    findButton(element, "Create a pipeline for this connection").props.onClick();
    expect(onCreate).toHaveBeenCalledOnce();
  });

  it("shows a load failure with a retry instead of claiming nothing uses it", () => {
    const { markup, element, onRetry } = usedBy({ error: "Boom" });
    expect(markup).toContain("Boom");
    expect(markup).not.toContain("No pipeline uses this connection yet.");
    findButton(element, "Try again").props.onClick();
    expect(onRetry).toHaveBeenCalledOnce();
  });

  it("never offers a sync of its own", () => {
    expect(usedBy({ pipelines: [] }).markup).not.toMatch(/Sync now/i);
  });
});

describe("WaitingEvents", () => {
  it("says how many events wait with no listener and offers the one action", () => {
    const { markup, element, onCreate } = waiting({
      waiting_events: 1234,
      waiting_reason: "no_listener",
    });
    expect(markup).toContain("1,234 events waiting, no pipeline listens.");
    findButton(element, "Create a pipeline for this connection").props.onClick();
    expect(onCreate).toHaveBeenCalledOnce();
  });

  it("names a capped count as at least that many", () => {
    const { markup } = waiting({
      waiting_events: 10000,
      waiting_events_capped: true,
      waiting_reason: "no_listener",
    });
    expect(markup).toContain("10,000+ events waiting");
  });

  it("links the paused pipeline when that is why events wait", () => {
    const { markup } = waiting({
      waiting_events: 3,
      waiting_reason: "listener_paused",
      waiting_pipeline_id: "d9",
    });
    expect(markup).toContain("3 events waiting because the pipeline that reads them is paused.");
    expect(markup).toContain("workspace_id=d9");
    expect(markup).not.toContain("Create a pipeline");
  });

  it("shows nothing when nothing waits", () => {
    expect(waiting({ waiting_events: 0 }).element).toBeNull();
  });
});
