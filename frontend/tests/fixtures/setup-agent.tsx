import { AuthProvider } from "../../src/providers/AuthProvider";
import { createRoot } from "react-dom/client";
import { MemoryRouter } from "react-router-dom";
import { AgentStep } from "../../src/modules/setup/AgentStep";
import type { ProjectSetupState } from "../../src/modules/setup/api";
import "../../src/index.css";

const setup: ProjectSetupState = {
  project_id: "p1", engagement_id: "e1", goal: "Example report",
  agent_choice: "chat_assistant", agent_connections: [],
  steps: [{key:"agent", status:"todo", detail:null}], complete:false,
  plan_tier:"business", seats_used:2, seats_limit:null, signup_goal:null,
  pending_input_requests:0,
};
createRoot(document.getElementById("root")!).render(
  <AuthProvider><MemoryRouter>
    <AgentStep projectId="p1" projectName="Example project" setup={setup}
      canRecordChoice={false} onSaved={(next) => {
        document.getElementById("root")!.dataset.saved = next.agent_connections.join(",");
      }} />
  </MemoryRouter></AuthProvider>,
);
