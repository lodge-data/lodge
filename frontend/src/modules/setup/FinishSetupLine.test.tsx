import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { expect, it } from "vitest";
import { FinishSetupLine } from "./FinishSetupLine";
import type { ProjectSetupState } from "./api";

it("shows outstanding questions even when the setup checklist is complete", () => {
  const setup: ProjectSetupState = {
    project_id: "p1",
    engagement_id: null,
    goal: null,
    agent_choice: null,
    agent_connections: [],
    steps: [],
    complete: true,
    data_map_ready: false,
    plan_tier: "free",
    seats_used: 1,
    seats_limit: null,
    signup_goal: null,
    pending_input_requests: 1,
    unapproved_access_changes: 0,
  };
  const html = renderToStaticMarkup(
    <MemoryRouter><FinishSetupLine projectId="p1" setup={setup} /></MemoryRouter>,
  );
  expect(html).toContain("1 waiting on you");
  expect(html).toContain("Review questions");
  expect(html).toContain("/projects/p1/setup");
});
