import { IconPlayerPlay } from "@tabler/icons-react";

import { Button } from "@/components/ui/button";

export function ResolutionDecisionToolbar({
  status,
  onStatusChange,
  onNewRun,
}: {
  status: string;
  onStatusChange: (status: string) => void;
  onNewRun: () => void;
}) {
  return (
    <>
      <select
        aria-label="Decision status"
        className="h-7 rounded border border-border bg-background px-2 text-[11px]"
        value={status}
        onChange={(event) => onStatusChange(event.target.value)}
      >
        <option value="proposed">Needs review</option>
        <option value="accepted">Accepted</option>
        <option value="rejected">Rejected</option>
      </select>
      <Button size="sm" className="h-7" onClick={onNewRun}>
        <IconPlayerPlay className="h-3.5 w-3.5" />
        New resolution run
      </Button>
    </>
  );
}
