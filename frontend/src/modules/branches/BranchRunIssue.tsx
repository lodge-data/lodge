import { IconAlertTriangle, IconX } from "@tabler/icons-react";
import { Popover } from "radix-ui";
import { useSurfaceOpen } from "@/components/ui/surface-activity";
import { Button } from "@/components/ui/button";
import { IconAction } from "@/components/ui/icon-action";
import { useI18n } from "@/lib/i18n";
import { RunProgress } from "./BranchReviewDetails";
import { failedRunChecks, readableKind } from "./branchReviewText";
import type { ProjectBranchRun } from "./api";

export function BranchRunIssue({ run }: { run: ProjectBranchRun }) {
  const { t } = useI18n();
  const popover = useSurfaceOpen({});
  const failed = failedRunChecks(run);
  if (!failed.length && run.status !== "failed") return null;
  const label =
    failed.length === 1
      ? t("Check failed")
      : failed.length
        ? t("{value0} branch checks failed", { value0: failed.length })
        : t("Action failed");
  return (
    <Popover.Root {...popover}>
      <Popover.Trigger asChild>
        <Button size="sm" variant="ghost" className="min-w-0 text-destructive">
          <IconAlertTriangle size={16} aria-hidden />
          <span className="truncate">{label}</span>
        </Button>
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content
          aria-label={label}
          align="end"
          sideOffset={4}
          collisionPadding={8}
          className="z-50 w-96 max-w-[calc(100vw-1rem)] max-h-[min(20rem,var(--radix-popover-content-available-height))] overflow-y-auto rounded-lg border bg-popover text-popover-foreground shadow-lg"
        >
          <div className="sticky top-0 flex items-center justify-between gap-2 border-b bg-popover px-3 py-1 text-label font-medium">
            {label}
            <Popover.Close asChild>
              <IconAction size="compact" label={t("Close")}>
                <IconX size={16} />
              </IconAction>
            </Popover.Close>
          </div>
          {failed.length > 0 && (
            <ul className="space-y-2 p-3 text-label">
              {failed.map((check, index) => (
                <li key={index} className="whitespace-pre-wrap break-words">
                  <span className="font-medium">
                    {readableKind(String(check.name ?? t("Check")))}
                  </span>{" "}
                  {String(check.detail ?? t("Failed"))}
                </li>
              ))}
            </ul>
          )}
          {run.status === "failed" && <RunProgress run={run} />}
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
}
