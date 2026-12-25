import { describe, expect, it } from "vitest";

import { buildCodingAgentBlock, buildStarterPrompt } from "./codingAgent";

const input = {
  origin: "https://lodge.example.com",
  apiKey: "exk_secret",
  projectId: "11111111-2222-4333-8444-555555555555",
  goal: "Track late work orders",
};

describe("buildCodingAgentBlock", () => {
  const block = buildCodingAgentBlock(input);

  it("sets the three environment variables", () => {
    expect(block).toContain("export LODGE_BASE_URL=https://lodge.example.com");
    expect(block).toContain("export LODGE_API_KEY=exk_secret");
    expect(block).toContain(`export LODGE_PROJECT_ID=${input.projectId}`);
  });

  it("adds the MCP server with a bearer header", () => {
    expect(block).toContain(
      'claude mcp add --transport http lodge https://lodge.example.com/api/mcp --header "Authorization: Bearer exk_secret"',
    );
  });

  it("puts the goal and the input request rules in the starter prompt", () => {
    expect(block).toContain("What I want to get done: Track late work orders");
    expect(block).toContain("input request");
    expect(block).toContain(`/api/projects/${input.projectId}/setup`);
    expect(block).toContain("Never ask me for passwords");
  });

  it("never puts the key in the starter prompt", () => {
    expect(
      buildStarterPrompt({ ...input, goal: input.goal }),
    ).not.toContain("exk_secret");
  });

  it("asks for the goal when none is saved", () => {
    expect(buildStarterPrompt({ ...input, goal: null })).toContain(
      "ask me first",
    );
  });
});
