import { Link } from "react-router-dom";

import { modelWorkspaceUrl } from "@/modules/models/modelWorkspaceUrl";
import {
  activeWorkStatusLabel,
  type ActiveWorkEntry,
} from "@/hooks/useProjectActiveWork";
import { useI18n } from "@/lib/i18n";

interface ActiveWorkSectionProps {
  projectId: string;
  items: ActiveWorkEntry[];
}

function workPath(projectId: string, item: ActiveWorkEntry): string | null {
  if (item.workspace_kind === "workflow_automation" && item.workspace_id) {
    return `/projects/${projectId}/automations/${item.workspace_id}`;
  }
  if (item.workspace_kind === "model_studio") {
    return modelWorkspaceUrl(projectId, { modelId: item.resource_id });
  }
  if (item.workspace_kind === "ontology") {
    return item.workspace_id
      ? `/projects/${projectId}/ontology-studio/${item.workspace_id}`
      : `/projects/${projectId}/ontology-studio`;
  }
  return null;
}

export function ActiveWorkSection({
  projectId,
  items,
}: ActiveWorkSectionProps) {
  const { t: i18nT } = useI18n();
  if (items.length === 0) return null;

  return (
    <section className="flex flex-col gap-2" aria-live="polite">
      <div className="text-caption font-medium uppercase tracking-[0.08em] text-muted-foreground/70">
        {i18nT("Active work")}
      </div>
      <div className="max-h-40 overflow-y-auto border border-border/60">
        {items.map((item) => {
          const path = workPath(projectId, item);
          const content = (
            <>
              <span className="min-w-0 flex-1 truncate">{item.label}</span>
              <span className="shrink-0 text-caption uppercase tracking-[0.06em] text-primary">
                {i18nT(activeWorkStatusLabel(item.status))}
              </span>
            </>
          );
          const className =
            "flex min-w-0 items-center gap-3 border-b border-border/40 px-2.5 py-1.5 text-xs last:border-b-0";
          return path ? (
            <Link
              key={item.id}
              to={path}
              className={`${className} hover:bg-surface-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring`}
            >
              {content}
            </Link>
          ) : (
            <div key={item.id} className={className}>
              {content}
            </div>
          );
        })}
      </div>
    </section>
  );
}
