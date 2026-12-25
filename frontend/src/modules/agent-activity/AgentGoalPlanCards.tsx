import {
  IconCircle,
  IconCircleCheckFilled,
  IconCircleDot,
  IconTarget,
} from "@tabler/icons-react";
import { defineSourceText, useI18n } from "@/lib/i18n";

type PlanItemView = {
  step: string;
  status: string;
};

export function AgentPlanCard({ input }: { input?: Record<string, unknown> }) {
  const { t: i18nT } = useI18n();
  const plan = planItemsFromInput(input);
  const explanation = stringField(input?.explanation);
  return (
    <AgentControlCard
      icon={<IconCircleDot className="h-4 w-4 text-primary" aria-hidden />}
      title={i18nT("Plan")}
      subtitle={explanation}
    >
      {plan.length > 0 && (
        <ol className="mt-2.5 space-y-2">
          {plan.map((item) => (
            <li
              key={`${item.status}-${item.step}`}
              className="flex items-start gap-2.5"
            >
              <PlanStatusIcon status={item.status} />
              <span
                className={`min-w-0 text-label leading-snug ${
                  item.status === "completed"
                    ? "text-muted-foreground line-through"
                    : "text-foreground"
                }`}
              >
                {item.step}
              </span>
            </li>
          ))}
        </ol>
      )}
    </AgentControlCard>
  );
}

function PlanStatusIcon({ status }: { status: string }) {
  const base = "mt-0.5 h-4 w-4 shrink-0";
  if (status === "completed") {
    return (
      <IconCircleCheckFilled
        className={`${base} text-emerald-500`}
        aria-hidden
      />
    );
  }
  if (status === "in_progress") {
    return <IconCircleDot className={`${base} text-primary`} aria-hidden />;
  }
  return (
    <IconCircle className={`${base} text-muted-foreground/50`} aria-hidden />
  );
}

export function AgentGoalCard({
  tool,
  input,
}: {
  tool: string;
  input?: Record<string, unknown>;
}) {
  const { t: i18nT } = useI18n();
  const objective = stringField(input?.objective);
  const status = stringField(input?.status);
  if (tool === "create_goal") {
    return (
      <AgentControlCard
        icon={<IconTarget className="h-4 w-4 text-primary" aria-hidden />}
        title={i18nT("Goal")}
        subtitle={objective ?? defineSourceText("Started a goal for this work")}
      />
    );
  }
  return (
    <AgentControlCard
      icon={
        status === "complete" ? (
          <IconCircleCheckFilled
            className="h-4 w-4 text-emerald-500"
            aria-hidden
          />
        ) : (
          <IconTarget className="h-4 w-4 text-primary" aria-hidden />
        )
      }
      title={
        status === "complete"
          ? i18nT("Goal complete")
          : status === "blocked"
            ? i18nT("Goal blocked")
            : i18nT("Goal updated")
      }
      subtitle={status ? defineSourceText("Status: {value0}", { value0: humanizePlanStatus(status) }) : null}
    />
  );
}

// Rendered inside AgentActivityToolCard, which already supplies the bordered
// container, status pill, and a "Technical details" disclosure — so this stays
// chrome-light (icon + title + body) to avoid a redundant card-in-card.
function AgentControlCard({
  icon,
  title,
  subtitle,
  children,
}: {
  icon: React.ReactNode;
  title: string;
  subtitle?: string | null;
  children?: React.ReactNode;
}) {
  return (
    <div className="rounded-lg border border-border/40 bg-muted/20 px-3 py-2.5">
      <div className="flex items-start gap-2.5">
        <span className="mt-0.5 shrink-0">{icon}</span>
        <div className="min-w-0 flex-1">
          <div className="text-label font-semibold text-foreground">
            {title}
          </div>
          {subtitle && (
            <div className="mt-0.5 text-label leading-snug text-muted-foreground">
              {subtitle}
            </div>
          )}
        </div>
      </div>
      {children}
    </div>
  );
}

function planItemsFromInput(input?: Record<string, unknown>): PlanItemView[] {
  const raw = input?.plan;
  if (!Array.isArray(raw)) return [];
  return raw
    .map((item): PlanItemView | null => {
      if (!item || typeof item !== "object") return null;
      const record = item as Record<string, unknown>;
      const step = stringField(record.step);
      const status = stringField(record.status) ?? "pending";
      if (!step) return null;
      return { step, status };
    })
    .filter((item): item is PlanItemView => item !== null);
}

function humanizePlanStatus(status: string): string {
  return status.replace(/_/g, " ");
}

function stringField(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value.trim() : null;
}
