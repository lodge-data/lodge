import { apiFetch } from "@/api/client";

export type SetupStepKey =
  | "goal"
  | "agent"
  | "data"
  | "first_app"
  | "team";

export type AgentChoice = "built_in" | "coding_agent" | "chat_assistant";

export interface SetupStep {
  key: SetupStepKey;
  status: "todo" | "done";
  detail: string | null;
}

export interface ProjectSetupState {
  project_id: string;
  engagement_id: string | null;
  goal: string | null;
  /** The project's recorded preference. It does not complete the agent step. */
  agent_choice: AgentChoice | null;
  /** The AI the signed-in person has connected; the agent step is done when non-empty. */
  agent_connections: AgentChoice[];
  steps: SetupStep[];
  complete: boolean;
  /** The Data Map has at least one kind of item. Unlocked by data, not a step. */
  data_map_ready: boolean;
  plan_tier: string;
  seats_used: number;
  seats_limit: number | null;
  signup_goal: string | null;
  pending_input_requests: number;
  /**
   * Access changes nobody approved, found by persona checks. Counted only for
   * someone who can review and accept them; 0 for everyone else.
   */
  unapproved_access_changes: number;
}

export type InputRequestKind =
  | "choose"
  | "confirm"
  | "connect"
  | "free_text"
  | "invite";

export type InputRequestStatus = "pending" | "answered" | "dismissed";

export interface InputRequestOption {
  value: unknown;
  label: string;
  description?: string | null;
}

export interface InputRequest {
  id: string;
  project_id: string;
  engagement_id: string | null;
  conversation_id?: string | null;
  kind: InputRequestKind;
  title: string;
  body: string;
  options: InputRequestOption[];
  default_value: unknown;
  connector_type: string | null;
  payload: Record<string, unknown>;
  status: InputRequestStatus;
  answer: unknown;
  requested_by_user_id: string | null;
  requested_via: "in_app_agent" | "api_key" | "mcp" | "session";
  created_at: string;
  answered_at: string | null;
}

export function fetchSetupState(
  projectId: string,
  signal?: AbortSignal,
): Promise<ProjectSetupState> {
  return apiFetch<ProjectSetupState>(`/projects/${projectId}/setup`, {
    signal,
  });
}

export function saveSetupGoal(
  projectId: string,
  goal: string,
): Promise<ProjectSetupState> {
  return apiFetch<ProjectSetupState>(`/projects/${projectId}/setup/goal`, {
    method: "PUT",
    body: JSON.stringify({ goal }),
  });
}

export function saveSetupAgent(
  projectId: string,
  agentChoice: AgentChoice,
): Promise<ProjectSetupState> {
  return apiFetch<ProjectSetupState>(`/projects/${projectId}/setup/agent`, {
    method: "PUT",
    body: JSON.stringify({ agent_choice: agentChoice }),
  });
}

export function fetchPendingInputRequests(
  projectId: string,
  signal?: AbortSignal,
): Promise<InputRequest[]> {
  return apiFetch<InputRequest[]>(
    `/projects/${projectId}/input-requests?status=pending`,
    { signal },
  );
}

export function answerInputRequest(
  projectId: string,
  requestId: string,
  answer: unknown,
): Promise<InputRequest> {
  return apiFetch<InputRequest>(
    `/projects/${projectId}/input-requests/${requestId}/answer`,
    { method: "POST", body: JSON.stringify({ answer }) },
  );
}

export function dismissInputRequest(
  projectId: string,
  requestId: string,
): Promise<InputRequest> {
  return apiFetch<InputRequest>(
    `/projects/${projectId}/input-requests/${requestId}/dismiss`,
    { method: "POST" },
  );
}

export function fetchInputRequest(
  projectId: string,
  requestId: string,
  signal?: AbortSignal,
): Promise<InputRequest> {
  return apiFetch<InputRequest>(
    `/projects/${projectId}/input-requests/${requestId}`,
    { signal },
  );
}
