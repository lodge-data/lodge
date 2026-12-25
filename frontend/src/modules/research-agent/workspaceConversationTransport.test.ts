// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi, type Mock } from "vitest";
import {
  setApiEnvironmentContext,
  setApiFetchTransport,
  type ApiFetchTransport,
} from "@/api/client";
import { apiContextScope, apiReadScope } from "@/api/readScope";
import { publishAuthBoundary } from "@/lib/authBoundary";
import { createWorkspaceConversationOnce } from "./workspaceTabRequests";

const response = (id: string) =>
  new Response(JSON.stringify({ id }), {
    headers: { "Content-Type": "application/json" },
  });
let replies: ((value: Response) => void)[];
let transport: Mock<ApiFetchTransport>;
beforeEach(() => {
  replies = [];
  transport = vi.fn<ApiFetchTransport>(
    () => new Promise<Response>((done) => replies.push(done)),
  );
  setApiFetchTransport(transport);
  setApiEnvironmentContext({
    projectId: "project",
    tenantId: "tenant",
    environmentId: null,
  });
  publishAuthBoundary(true);
});
afterEach(() => {
  setApiFetchTransport(null);
  setApiEnvironmentContext(null);
});

it("coalesces through the real mutation transport and preserves explicit New chat", async () => {
  const context = apiContextScope(),
    read = apiReadScope();
  const first = createWorkspaceConversationOnce("project");
  expect(apiReadScope()).toBeGreaterThan(read);
  expect(apiContextScope()).toBe(context);
  expect(createWorkspaceConversationOnce("project")).toBe(first);
  expect(transport).toHaveBeenCalledTimes(1);
  replies[0](response("first"));
  expect(await first).toEqual({ id: "first" });
  expect(await createWorkspaceConversationOnce("project")).toEqual({
    id: "first",
  });
  expect(transport).toHaveBeenCalledTimes(1);
  const explicit = createWorkspaceConversationOnce("project", true);
  expect(transport).toHaveBeenCalledTimes(2);
  replies[1](response("explicit"));
  expect(await explicit).toEqual({ id: "explicit" });
});

it.each(["auth", "tenant", "project", "branch", "transport"])(
  "isolates pending and recent creation across a %s boundary",
  async (boundary) => {
    const old = createWorkspaceConversationOnce("project");
    const rejected = expect(old).rejects.toThrow("Could not start the chat");
    if (boundary === "auth") {
      publishAuthBoundary(false);
      publishAuthBoundary(true);
    } else if (boundary === "transport") {
      setApiFetchTransport((path, init) => transport(path, init));
    } else {
      setApiEnvironmentContext({
        projectId: boundary === "project" ? "another-project" : "project",
        tenantId: boundary === "tenant" ? "another-tenant" : "tenant",
        environmentId: boundary === "branch" ? "branch" : null,
      });
    }
    const current = createWorkspaceConversationOnce("project");
    expect(current).not.toBe(old);
    expect(transport).toHaveBeenCalledTimes(2);
    replies[1](response("current"));
    expect(await current).toEqual({ id: "current" });
    replies[0](response("old"));
    await rejected;
    expect(await createWorkspaceConversationOnce("project")).toEqual({
      id: "current",
    });
    expect(transport).toHaveBeenCalledTimes(2);
  },
);

it("does not coalesce distinct projects or retain a failed creation", async () => {
  const first = createWorkspaceConversationOnce("project");
  const failure = expect(first).rejects.toThrow();
  const other = createWorkspaceConversationOnce("other");
  expect(transport).toHaveBeenCalledTimes(2);
  replies[0](new Response("failure", { status: 500 }));
  replies[1](response("other"));
  await failure;
  expect(await other).toEqual({ id: "other" });
  const retry = createWorkspaceConversationOnce("project");
  expect(transport).toHaveBeenCalledTimes(3);
  replies[2](response("retry"));
  expect(await retry).toEqual({ id: "retry" });
});
