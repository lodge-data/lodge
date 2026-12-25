import { IconAlertTriangle, IconCircleCheck } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import {
  nodeIdForIssue,
  type OperationsValidationIssue,
} from "./operationsWorkbenchModel";
import { useI18n } from "@/lib/i18n";

export function OperationsValidationPanel({
  issues,
  onOpenIssue,
}: {
  issues: OperationsValidationIssue[];
  onOpenIssue: (nodeId: string) => void;
}) {
  const { t: i18nT } = useI18n();
  const errors = issues.filter((issue) => issue.severity === "error").length;
  const warnings = issues.length - errors;

  return (
    <section className="flex min-h-0 flex-1 flex-col bg-background">
      <header className="shrink-0 border-b border-border px-4 py-3">
        <h3 className="text-base font-semibold">{i18nT("Validation")}</h3>
        <p className="text-xs text-muted-foreground">
          {issues.length
            ? i18nT("{value0} errors / {value1} warnings", {
                value0: errors,
                value1: warnings,
              })
            : i18nT("No object/action definition issues found.")}
        </p>
      </header>
      <div className="min-h-0 flex-1 overflow-y-auto p-3">
        {issues.length ? (
          <div className="space-y-2">
            {issues.map((issue) => {
              const nodeId = nodeIdForIssue(issue);
              return (
                <article
                  key={issue.id}
                  className="rounded-lg border border-border bg-background p-3 shadow-sm"
                >
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <IconAlertTriangle
                          className={cn(
                            "h-4 w-4 shrink-0",
                            issue.severity === "error"
                              ? "text-destructive"
                              : "text-amber-500",
                          )}
                        />
                        <h4 className="text-sm font-semibold leading-snug">
                          {i18nT(issue.title)}
                        </h4>
                      </div>
                      <p className="mt-1 text-xs text-muted-foreground">
                        {i18nT(issue.detail)}
                      </p>
                    </div>
                    {nodeId ? (
                      <Button
                        size="sm"
                        variant="outline"
                        className="h-7 px-2 text-xs"
                        onClick={() => onOpenIssue(nodeId)}
                      >
                        {i18nT("Open")}
                      </Button>
                    ) : null}
                  </div>
                </article>
              );
            })}
          </div>
        ) : (
          <div className="flex h-full min-h-[220px] items-center justify-center rounded-lg border border-dashed border-border bg-muted/20">
            <div className="space-y-2 text-center text-sm text-muted-foreground">
              <IconCircleCheck className="mx-auto h-8 w-8 text-emerald-500" />
              <p>{i18nT("No validation issues.")}</p>
            </div>
          </div>
        )}
      </div>
    </section>
  );
}
