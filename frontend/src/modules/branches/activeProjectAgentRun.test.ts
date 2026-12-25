import { describe, expect, it } from "vitest";

import {
  assertProjectAgentCanSwitchBranch,
  assertProjectAgentIdle,
  rebindProjectAgentRunToBranch,
  registerActiveProjectAgentRun,
} from "./activeProjectAgentRun";

describe("active project agent branch lock", () => {
  it("allows the current branch and blocks another branch or Main", () => {
    const release = registerActiveProjectAgentRun({
      projectId: "project-current",
      environmentId: "branch-a",
      conversationId: "conversation-a",
    });
    try {
      expect(() =>
        assertProjectAgentCanSwitchBranch("project-current", "branch-a"),
      ).not.toThrow();
      expect(() =>
        assertProjectAgentCanSwitchBranch("project-current", "branch-b"),
      ).toThrow(/Stop the running agent/);
      expect(() =>
        assertProjectAgentCanSwitchBranch("project-current", null),
      ).toThrow(/Stop the running agent/);
      expect(() => assertProjectAgentIdle("project-current")).toThrow(
        /Stop the running agent/,
      );
    } finally {
      release();
    }
    expect(() => assertProjectAgentIdle("project-current")).not.toThrow();
  });

  it("moves the live run lock with an agent-initiated checkout", () => {
    const release = registerActiveProjectAgentRun({
      projectId: "project-checkout",
      environmentId: null,
      conversationId: "conversation-checkout",
    });
    try {
      rebindProjectAgentRunToBranch(
        "project-checkout",
        "conversation-checkout",
        "branch-created-by-agent",
      );
      expect(() =>
        assertProjectAgentCanSwitchBranch(
          "project-checkout",
          "branch-created-by-agent",
        ),
      ).not.toThrow();
      expect(() =>
        assertProjectAgentCanSwitchBranch("project-checkout", null),
      ).toThrow(/Stop the running agent/);
    } finally {
      release();
    }
  });

  it("keeps the lock until every concurrent project run is released", () => {
    const releaseFirst = registerActiveProjectAgentRun({
      projectId: "project-concurrent",
      environmentId: "branch-a",
      conversationId: "conversation-a",
    });
    const releaseSecond = registerActiveProjectAgentRun({
      projectId: "project-concurrent",
      environmentId: "branch-a",
      conversationId: "conversation-b",
    });
    releaseSecond();
    expect(() => assertProjectAgentIdle("project-concurrent")).toThrow(
      /Stop the running agent/,
    );
    releaseFirst();
    expect(() => assertProjectAgentIdle("project-concurrent")).not.toThrow();
  });
});
