import {
  IconAlertTriangle,
  IconCircleCheck,
  IconEye,
  IconX,
} from "@tabler/icons-react";
import type { NetworkSituation } from "./NetworkWorkspace-snapshot";
import { useI18n } from "@/lib/i18n";

interface Props {
  situation: NetworkSituation;
  onOpen: () => void;
  onDismiss: () => void;
}

const STATUS_ICON = {
  active: IconAlertTriangle,
  monitoring: IconEye,
  resolved: IconCircleCheck,
};

export function SituationStrip({ situation, onOpen, onDismiss }: Props) {
  const { t: i18nT } = useI18n();
  const StatusIcon = STATUS_ICON[situation.status];
  return (
    <div className="absolute left-1/2 top-2 z-20 flex max-w-[min(38rem,calc(100%-2rem))] -translate-x-1/2 items-center rounded border border-border bg-background/95 shadow-lg backdrop-blur">
      <button
        type="button"
        onClick={onOpen}
        className="flex min-w-0 items-center gap-2 px-2.5 py-1.5 text-left hover:bg-surface-hover"
        aria-label={i18nT("Open situation {value0}", {
          value0: situation.title,
        })}
      >
        <StatusIcon className="h-4 w-4 shrink-0 text-amber-500" />
        <span className="min-w-0">
          <span className="block truncate text-xs font-semibold">
            {situation.title}
          </span>
          <span className="block truncate text-caption text-muted-foreground">
            {situation.next_action || situation.question || situation.summary}
          </span>
        </span>
        <span className="shrink-0 text-caption uppercase text-muted-foreground">
          {situation.status}
        </span>
      </button>
      <button
        type="button"
        onClick={onDismiss}
        className="mr-1 rounded p-1 text-muted-foreground hover:bg-surface-hover hover:text-foreground"
        aria-label={i18nT("Dismiss situation {value0}", {
          value0: situation.title,
        })}
      >
        <IconX className="h-3.5 w-3.5" />
      </button>
    </div>
  );
}
