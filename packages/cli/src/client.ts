/**
 * Typed HTTP client for Lodge's reviewed public API.
 *
 * Uses Authorization: Bearer <apiKey> and optional X-Lodge-Branch-Id.
 * API keys are never echoed in error messages or logs.
 */

import type {
  AgentInstructionsResponse,
  AppBuildPublicationRead,
  AppBuildRead,
  AppWorkspaceRead,
  AppWorkspaceSummary,
  AppWorkspaceUpdateResult,
  AuthMeResponse,
  BranchChangeRead,
  EffectiveOntologyResponse,
  ExternalAppRead,
  FunctionDryRunResponse,
  FunctionPreviewStatusRead,
  OperationRunSummary,
  OperationTypeRead,
  ProjectBranchRead,
  ProjectFunctionRead,
  ProjectSetupResponse,
  ProjectSummary,
} from "./client_types.js";

export * from "./client_types.js";

export class LodgeApiError extends Error {
  readonly status: number;
  readonly body: unknown;

  constructor(status: number, message: string, body: unknown) {
    super(message);
    this.name = "LodgeApiError";
    this.status = status;
    this.body = body;
  }
}

export interface RequestOptions {
  method?: string;
  query?: Record<string, string | number | boolean | undefined | null>;
  body?: unknown;
  branchId?: string | null;
  headers?: Record<string, string>;
  timeoutMs?: number;
}

export class LodgeClient {
  readonly baseUrl: string;
  private readonly apiKey: string;

  constructor(baseUrl: string, apiKey: string) {
    this.baseUrl = baseUrl.replace(/\/+$/, "");
    this.apiKey = apiKey.trim();
  }

  async request<T>(path: string, options: RequestOptions = {}): Promise<T> {
    const method = (options.method ?? "GET").toUpperCase();
    const url = new URL(`${this.baseUrl}${path.startsWith("/") ? path : `/${path}`}`);
    if (options.query) {
      for (const [key, value] of Object.entries(options.query)) {
        if (value !== undefined && value !== null && value !== "") {
          url.searchParams.set(key, String(value));
        }
      }
    }

    const headers: Record<string, string> = {
      Accept: "application/json",
      Authorization: `Bearer ${this.apiKey}`,
      ...(options.headers ?? {}),
    };
    if (options.branchId) {
      headers["X-Lodge-Branch-Id"] = options.branchId;
    }

    let payload: string | undefined;
    if (options.body !== undefined) {
      headers["Content-Type"] = "application/json";
      payload = JSON.stringify(options.body);
    }

    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), options.timeoutMs ?? 60_000);
    let response: Response;
    try {
      response = await fetch(url, {
        method,
        headers,
        body: payload,
        signal: controller.signal,
      });
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      throw new Error(`Network error calling ${method} ${url.pathname}: ${msg}`);
    } finally {
      clearTimeout(timer);
    }

    const rawText = await response.text();
    let parsed: unknown = null;
    if (rawText) {
      try {
        parsed = JSON.parse(rawText);
      } catch {
        parsed = rawText;
      }
    }

    if (!response.ok) {
      const detail = extractErrorDetail(parsed, response.status, response.statusText);
      throw new LodgeApiError(
        response.status,
        `${method} ${url.pathname} failed (${response.status}): ${detail}`,
        parsed
      );
    }
    return parsed as T;
  }

  getMe(): Promise<AuthMeResponse> {
    return this.request<AuthMeResponse>("/api/auth/me");
  }

  listMyProjects(): Promise<ProjectSummary[]> {
    return this.request<ProjectSummary[]>("/api/auth/me/projects");
  }

  getProjectSetup(projectId: string): Promise<ProjectSetupResponse> {
    return this.request<ProjectSetupResponse>(`/api/projects/${encodeURIComponent(projectId)}/setup`);
  }

  getAgentInstructions(topic?: string): Promise<AgentInstructionsResponse> {
    return this.request<AgentInstructionsResponse>("/api/agent-instructions", {
      query: topic ? { topic } : undefined,
    });
  }

  getEffectiveOntology(projectId: string, branchId?: string | null): Promise<EffectiveOntologyResponse> {
    return this.request<EffectiveOntologyResponse>(
      `/api/projects/${encodeURIComponent(projectId)}/ontology/effective`,
      { branchId }
    );
  }

  listOperationTypes(projectId: string, branchId?: string | null): Promise<OperationTypeRead[]> {
    return this.request<OperationTypeRead[]>("/api/ontology/operation-types", {
      query: { project_id: projectId },
      branchId,
    });
  }

  listOperationRuns(projectId: string, branchId?: string | null): Promise<OperationRunSummary[]> {
    return this.request<OperationRunSummary[]>("/api/ontology/operation-runs", {
      query: { project_id: projectId, limit: 100 },
      branchId,
    });
  }

  listAppWorkspaces(projectId: string, branchId?: string | null): Promise<AppWorkspaceSummary[]> {
    return this.request<AppWorkspaceSummary[]>("/api/app-workspaces", {
      query: { project_id: projectId },
      branchId,
    });
  }

  getAppWorkspace(workspaceId: string, branchId?: string | null): Promise<AppWorkspaceRead> {
    return this.request<AppWorkspaceRead>(
      `/api/app-workspaces/${encodeURIComponent(workspaceId)}`,
      { branchId }
    );
  }

  patchAppWorkspace(
    workspaceId: string,
    body: {
      expected_revision: number;
      files_upsert?: Record<string, string>;
      directories_upsert?: string[];
      delete_paths?: string[];
    },
    branchId?: string | null
  ): Promise<AppWorkspaceUpdateResult> {
    return this.request<AppWorkspaceUpdateResult>(
      `/api/app-workspaces/${encodeURIComponent(workspaceId)}`,
      { method: "PATCH", body, branchId }
    );
  }

  startAppBuild(
    workspaceId: string,
    revision: number,
    branchId?: string | null
  ): Promise<AppBuildRead> {
    return this.request<AppBuildRead>(
      `/api/app-workspaces/${encodeURIComponent(workspaceId)}/publication/builds`,
      {
        method: "POST",
        body: { revision, theme: { mode: "system", tone: "neutral", tokens: {} } },
        branchId,
      }
    );
  }

  getAppBuild(workspaceId: string, jobId: string): Promise<AppBuildRead> {
    return this.request<AppBuildRead>(
      `/api/app-workspaces/${encodeURIComponent(workspaceId)}/publication/builds/${encodeURIComponent(jobId)}`
    );
  }

  publishAppBuild(
    workspaceId: string,
    jobId: string,
    body: { source_project_ids?: string[]; evidence_document_ids?: string[] }
  ): Promise<AppBuildPublicationRead> {
    return this.request<AppBuildPublicationRead>(
      `/api/app-workspaces/${encodeURIComponent(workspaceId)}/publication/builds/${encodeURIComponent(jobId)}/publish`,
      { method: "POST", body }
    );
  }

  setPublicationAccess(
    workspaceId: string,
    accessMode: string
  ): Promise<Record<string, unknown>> {
    return this.request<Record<string, unknown>>(
      `/api/app-workspaces/${encodeURIComponent(workspaceId)}/publication/access`,
      { method: "PUT", body: { mode: accessMode } }
    );
  }

  listBranches(projectId: string): Promise<ProjectBranchRead[]> {
    return this.request<ProjectBranchRead[]>("/api/admin/pipelines/branches", {
      query: { project_id: projectId },
    });
  }

  createBranch(projectId: string, name: string, description?: string): Promise<ProjectBranchRead> {
    return this.request<ProjectBranchRead>("/api/admin/pipelines/branches", {
      method: "POST",
      body: { project_id: projectId, name, description },
    });
  }

  listBranchChanges(branchId: string): Promise<BranchChangeRead[]> {
    return this.request<BranchChangeRead[]>(
      `/api/admin/pipelines/branches/${encodeURIComponent(branchId)}/changes`
    );
  }

  createExternalApp(projectId: string, name: string): Promise<ExternalAppRead> {
    return this.request<ExternalAppRead>(
      `/api/projects/${encodeURIComponent(projectId)}/external-apps`,
      { method: "POST", body: { name } }
    );
  }

  listFunctions(projectId: string, branchId?: string | null): Promise<ProjectFunctionRead[]> {
    return this.request<ProjectFunctionRead[]>("/api/ontology/functions", {
      query: { project_id: projectId },
      branchId,
    });
  }

  updateFunctionSource(
    functionId: string,
    sourceCode: string,
    branchId?: string | null
  ): Promise<ProjectFunctionRead> {
    return this.request<ProjectFunctionRead>(
      `/api/ontology/functions/${encodeURIComponent(functionId)}/source`,
      { method: "PATCH", body: { source_code: sourceCode }, branchId }
    );
  }

  dryRunFunction(
    functionId: string,
    body: {
      source_code?: string | null;
      settings?: Record<string, unknown>;
      inputs?: Array<Record<string, unknown>>;
    },
    branchId?: string | null
  ): Promise<FunctionDryRunResponse> {
    return this.request<FunctionDryRunResponse>(
      `/api/ontology/functions/${encodeURIComponent(functionId)}/dry-run`,
      { method: "POST", body, branchId, timeoutMs: 120_000 }
    );
  }

  startFunctionPreviewJob(
    functionId: string,
    body: {
      source_code?: string | null;
      settings?: Record<string, unknown>;
      inputs?: Array<Record<string, unknown>>;
    },
    branchId?: string | null
  ): Promise<FunctionPreviewStatusRead> {
    return this.request<FunctionPreviewStatusRead>(
      `/api/ontology/functions/${encodeURIComponent(functionId)}/dry-run-jobs`,
      { method: "POST", body, branchId }
    );
  }

  getFunctionPreviewJob(functionId: string, jobId: string): Promise<FunctionPreviewStatusRead> {
    return this.request<FunctionPreviewStatusRead>(
      `/api/ontology/functions/${encodeURIComponent(functionId)}/dry-run-jobs/${encodeURIComponent(jobId)}`
    );
  }
}

function extractErrorDetail(body: unknown, status: number, statusText: string): string {
  if (typeof body === "string" && body.trim()) return body.trim().slice(0, 400);
  if (body && typeof body === "object") {
    const rec = body as Record<string, unknown>;
    if (typeof rec.detail === "string") return rec.detail;
    if (typeof rec.message === "string") return rec.message;
    if (rec.detail !== undefined) return JSON.stringify(rec.detail).slice(0, 400);
  }
  return statusText || `HTTP ${status}`;
}
