
import { defineSourceText } from "@/lib/i18n";
export interface ActiveProjectAgentRun {
  projectId: string;
  environmentId: string | null;
  conversationId: string | null;
  requestStop?: () => Promise<void>;
}

interface RegisteredProjectAgentRun extends ActiveProjectAgentRun {
  token: symbol;
}

const activeRuns = new Map<string, Map<symbol, RegisteredProjectAgentRun>>();

export function registerActiveProjectAgentRun(
  run: ActiveProjectAgentRun,
): () => void {
  const registered: RegisteredProjectAgentRun = {
    ...run,
    token: Symbol(run.projectId),
  };
  const projectRuns =
    activeRuns.get(run.projectId) ??
    new Map<symbol, RegisteredProjectAgentRun>();
  projectRuns.set(registered.token, registered);
  activeRuns.set(run.projectId, projectRuns);
  return () => {
    const current = activeRuns.get(run.projectId);
    current?.delete(registered.token);
    if (current?.size === 0) {
      activeRuns.delete(run.projectId);
    }
  };
}

export function assertProjectAgentCanSwitchBranch(
  projectId: string,
  destinationEnvironmentId: string | null,
): void {
  const runs = activeRuns.get(projectId);
  if (
    !runs ||
    [...runs.values()].every(
      (active) => active.environmentId === destinationEnvironmentId,
    )
  ) {
    return;
  }
  throw new Error(
    defineSourceText("Stop the running agent and wait for it to finish before switching branches."),
  );
}

export function assertProjectAgentIdle(projectId: string): void {
  if (!activeRuns.has(projectId)) return;
  throw new Error(
    defineSourceText("Stop the running agent and wait for it to finish before creating a branch."),
  );
}

export function rebindProjectAgentRunToBranch(
  projectId: string,
  conversationId: string,
  destinationEnvironmentId: string | null,
): void {
  const runs = activeRuns.get(projectId);
  if (!runs) return;
  for (const run of runs.values()) {
    if (run.conversationId === conversationId) {
      run.environmentId = destinationEnvironmentId;
    }
  }
}

export async function stopProjectAgentRunsBeforeSwitch(
  projectId: string,
  destinationEnvironmentId: string | null,
): Promise<void> {
  const conflicting = () =>
    [...(activeRuns.get(projectId)?.values() ?? [])].filter(
      (run) => run.environmentId !== destinationEnvironmentId,
    );
  const initial = conflicting();
  if (!initial.length) return;
  if (initial.some((run) => !run.requestStop)) {
    throw new Error(defineSourceText("The running agent cannot be stopped from this client."));
  }
  await Promise.all(initial.map((run) => run.requestStop?.()));
  const deadline = Date.now() + 15_000;
  while (conflicting().length && Date.now() < deadline) {
    await new Promise((resolve) => window.setTimeout(resolve, 100));
  }
  if (conflicting().length) {
    throw new Error(
      defineSourceText("The agent did not stop before the branch switch timed out."),
    );
  }
}
