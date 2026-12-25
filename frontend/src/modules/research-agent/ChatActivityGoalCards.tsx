import { lazy, Suspense } from "react";

const LazyAgentPlanCard = lazy(() =>
  import("@/modules/agent-activity/AgentGoalPlanCards").then((module) => ({
    default: module.AgentPlanCard,
  })),
);
const LazyAgentGoalCard = lazy(() =>
  import("@/modules/agent-activity/AgentGoalPlanCards").then((module) => ({
    default: module.AgentGoalCard,
  })),
);

export function ChatActivityPlanCard({
  input,
}: {
  input?: Record<string, unknown>;
}) {
  return (
    <Suspense fallback={<AgentControlCardSkeleton />}>
      <LazyAgentPlanCard input={input} />
    </Suspense>
  );
}

export function ChatActivityGoalCard({
  tool,
  input,
}: {
  tool: string;
  input?: Record<string, unknown>;
}) {
  return (
    <Suspense fallback={<AgentControlCardSkeleton />}>
      <LazyAgentGoalCard tool={tool} input={input} />
    </Suspense>
  );
}

function AgentControlCardSkeleton() {
  return (
    <div
      className="rounded-lg border border-border/40 bg-muted/20 px-3 py-2.5"
      aria-hidden="true"
    >
      <div className="flex items-start gap-2.5">
        <div className="mt-0.5 h-4 w-4 shrink-0 animate-pulse rounded-full bg-muted" />
        <div className="min-w-0 flex-1 space-y-2">
          <div className="h-3 w-20 animate-pulse rounded-sm bg-muted" />
          <div className="h-3 w-44 max-w-full animate-pulse rounded-sm bg-muted" />
        </div>
      </div>
    </div>
  );
}
