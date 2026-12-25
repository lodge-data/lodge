import { IconLockOpen } from "@tabler/icons-react";
import { Link } from "react-router-dom";

import { Button } from "@/components/ui/button";
import { defineSourceText as i18nT } from "@/lib/i18n";
import { useProjectSetup } from "@/modules/setup/useProjectSetup";
import { personaChecksPath } from "./unapprovedChanges";

/**
 * Access changes nobody approved, said plainly where people already look, with
 * one click to review them. The server counts them only for someone who can
 * review and accept them, so everyone else sees nothing.
 */
export function UnapprovedChangesCard({
  projectId,
  count: given,
}: {
  projectId: string;
  /** The count from setup state the page already holds; read here when omitted. */
  count?: number;
}) {
  const { setup } = useProjectSetup(given === undefined ? projectId : null);
  const count = given ?? setup?.unapproved_access_changes ?? 0;
  if (count <= 0) return null;
  return (
    <section
      aria-label={i18nT("Access changes nobody approved")}
      data-testid="unapproved-access-card"
      className="grid gap-3 rounded-lg border border-amber-300/60 bg-amber-50/60 p-4 dark:border-amber-500/30 dark:bg-amber-950/20"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex min-w-0 gap-3">
          <IconLockOpen
            size={18}
            aria-hidden
            className="mt-0.5 shrink-0 text-amber-700 dark:text-amber-400"
          />
          <div className="grid min-w-0 gap-1">
            <h2 className="text-sm font-semibold">
              {count === 1
                ? i18nT("1 access change nobody approved")
                : i18nT("{count} access changes nobody approved", { count })}
            </h2>
            <p className="text-xs text-muted-foreground">
              {i18nT(
                "Some people can now open records that nobody accepted them opening. This usually happens when data is marked or linked differently, not when someone edits a rule. Check each change and accept it if it is right, or fix the access behind it.",
              )}
            </p>
          </div>
        </div>
        <Button asChild size="sm">
          <Link to={personaChecksPath(projectId)}>
            {count === 1 ? i18nT("Review it") : i18nT("Review them")}
          </Link>
        </Button>
      </div>
    </section>
  );
}
