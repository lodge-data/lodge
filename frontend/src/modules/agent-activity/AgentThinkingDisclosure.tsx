import { useState } from "react";
import {
  IconBulb,
  IconChevronDown,
  IconChevronRight,
} from "@tabler/icons-react";

import { MarkdownText } from "@/components/shared/MarkdownText";
import { useI18n } from "@/lib/i18n";
import {
  formatAgentStatusElapsed,
  useAgentStatusElapsed,
} from "@/modules/research-agent/useAgentStatusElapsed";

function thinkingPreview(content: string): string {
  return content
    .replace(/[*_`#>]+/g, "")
    .replace(/\s+/g, " ")
    .trim();
}

export function EmptyAgentWorkStatus() {
  const { t: i18nT } = useI18n();
  const elapsed = useAgentStatusElapsed();

  return (
    <div className="min-w-0 space-y-1.5 py-0.5 text-xs" aria-live="polite">
      <div className="text-muted-foreground tabular-nums">
        {i18nT("Working for {value0}", {
          value0: formatAgentStatusElapsed(elapsed),
        })}
      </div>
      <div className="flex items-center gap-2 px-1 py-0.5 text-muted-foreground">
        <IconBulb className="h-3.5 w-3.5 shrink-0 opacity-70" aria-hidden />
        <span className="lodge-thinking-shimmer font-medium">
          {i18nT("Thinking")}
        </span>
      </div>
    </div>
  );
}

export function AgentThinkingDisclosure({
  content,
  active = false,
}: {
  content: string;
  active?: boolean;
}) {
  const { t: i18nT } = useI18n();
  const [expanded, setExpanded] = useState(false);
  const preview = thinkingPreview(content);
  if (!preview) return null;

  if (active) {
    return <ActiveThinkingDisclosure content={content} preview={preview} />;
  }

  return (
    <div className="min-w-0 text-xs">
      <button
        type="button"
        onClick={() => setExpanded((current) => !current)}
        aria-expanded={expanded}
        aria-label={
          expanded ? i18nT("Collapse thinking") : i18nT("Expand thinking")
        }
        className="group/thought flex w-full min-w-0 items-center gap-2 rounded-md px-1.5 py-1 text-left text-muted-foreground transition-colors hover:bg-muted/60 hover:text-foreground"
      >
        <IconBulb
          className="h-3.5 w-3.5 shrink-0 opacity-70 group-hover/thought:opacity-100"
          aria-hidden
        />
        <span className="min-w-0 flex-1 truncate">{preview}</span>
        {expanded ? (
          <IconChevronDown
            className="h-3 w-3 shrink-0 opacity-60 group-hover/thought:opacity-100"
            aria-hidden
          />
        ) : (
          <IconChevronRight
            className="h-3 w-3 shrink-0 opacity-0 transition-opacity group-hover/thought:opacity-70"
            aria-hidden
          />
        )}
      </button>
      {expanded ? (
        <div className="ml-2.5 mt-1 border-l border-border/60 pl-3 text-muted-foreground">
          <div className="prose prose-sm min-w-0 max-w-none break-words text-xs leading-relaxed text-muted-foreground dark:prose-invert">
            <MarkdownText>{content}</MarkdownText>
          </div>
        </div>
      ) : null}
    </div>
  );
}

function ActiveThinkingDisclosure({
  content,
  preview,
}: {
  content: string;
  preview: string;
}) {
  const { t: i18nT } = useI18n();
  const [expanded, setExpanded] = useState(false);
  const elapsed = useAgentStatusElapsed();

  return (
    <div className="min-w-0 space-y-1.5 text-xs" data-thinking-active="true">
      <div className="text-muted-foreground tabular-nums">
        {i18nT("Working for {value0}", {
          value0: formatAgentStatusElapsed(elapsed),
        })}
      </div>
      <button
        type="button"
        onClick={() => setExpanded((current) => !current)}
        aria-expanded={expanded}
        aria-label={
          expanded ? i18nT("Collapse thinking") : i18nT("Expand thinking")
        }
        className="group/thought flex w-full min-w-0 items-center gap-2 rounded-md px-1.5 py-1 text-left text-muted-foreground transition-colors hover:bg-muted/60 hover:text-foreground"
      >
        <IconBulb className="h-3.5 w-3.5 shrink-0 opacity-75" aria-hidden />
        <span className="lodge-thinking-shimmer min-w-0 flex-1 truncate">
          {preview}
        </span>
        {expanded ? (
          <IconChevronDown
            className="h-3 w-3 shrink-0 opacity-60"
            aria-hidden
          />
        ) : (
          <IconChevronRight
            className="h-3 w-3 shrink-0 opacity-0 transition-opacity group-hover/thought:opacity-70"
            aria-hidden
          />
        )}
      </button>
      {expanded ? (
        <div className="ml-2.5 mt-1 border-l border-border/60 pl-3 text-muted-foreground">
          <div className="prose prose-sm min-w-0 max-w-none break-words text-xs leading-relaxed text-muted-foreground dark:prose-invert">
            <MarkdownText>{content}</MarkdownText>
          </div>
        </div>
      ) : null}
    </div>
  );
}
