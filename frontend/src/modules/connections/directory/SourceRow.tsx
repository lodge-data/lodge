import { IconChevronRight } from "@tabler/icons-react";

import { Pill } from "@/components/ui/pill";
import type { ConnectionSync } from "../useConnectionSyncs";
import type { ProjectConnection } from "../useProjectConnections";
import { lastSyncLabel, sourceStatus } from "./sourceStatus";

/** One thing a connection brings into this project; opens its page. */
export function SourceRow({
  source,
  sync,
  onOpen,
}: {
  source: ProjectConnection;
  /** A sync started from this page, while it runs and how it ended. */
  sync?: ConnectionSync;
  onOpen: () => void;
}) {
  const status = sourceStatus(source, sync);
  return (
    <li>
      <button
        className="flex w-full min-w-0 flex-wrap items-center gap-3 px-3 py-2.5 text-left text-sm hover:bg-surface-hover"
        onClick={onOpen}
      >
        <span className="min-w-0 flex-1">
          <span className="block font-medium [overflow-wrap:anywhere]">{source.display_name}</span>
          <span className="block text-xs text-muted-foreground [overflow-wrap:anywhere]">
            {sync?.phase === "failed" ? sync.message : lastSyncLabel(source)}
          </span>
        </span>
        <span className="shrink-0">
          <Pill tone={status.tone}>{status.label}</Pill>
        </span>
        <IconChevronRight className="size-4 shrink-0 text-muted-foreground" />
      </button>
    </li>
  );
}
