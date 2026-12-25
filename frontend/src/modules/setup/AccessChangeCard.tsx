import { Link } from "react-router-dom";

import { Button } from "@/components/ui/button";
import { defineSourceText as i18nT } from "@/lib/i18n";
import { accessChangesPath } from "@/modules/viewAs/unapprovedChanges";
import type { InputRequest } from "./api";

/**
 * The decision card body for a drafted access change. Approvals happen in
 * Access Control rather than Setup, so this card summarizes the request and
 * links directly to the Access Control changes view.
 */
export function AccessChangeCard({
  projectId,
  request,
  changeId,
}: {
  projectId: string;
  request: InputRequest;
  changeId: string;
  onResolved?: (request: InputRequest) => void;
  onHold?: (request: InputRequest) => void;
}) {
  return (
    <div
      data-testid="access-change-card"
      data-change-id={changeId}
      className="flex min-w-0 flex-wrap items-center justify-between gap-3"
    >
      <div className="grid min-w-0 flex-1 gap-1">
        {request.body ? (
          <p className="whitespace-pre-wrap break-words text-xs text-muted-foreground">
            {request.body}
          </p>
        ) : null}
        <p className="text-caption text-muted-foreground">
          {i18nT("Review and approve this access change in Access Control.")}
        </p>
      </div>
      <Button asChild size="sm" className="shrink-0 rounded-md">
        <Link to={accessChangesPath(projectId)}>
          {i18nT("Review in Access")}
        </Link>
      </Button>
    </div>
  );
}
