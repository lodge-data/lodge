import { IconQuestionMark } from "@tabler/icons-react";
import type { ReactNode } from "react";

import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import { useI18n } from "@/lib/i18n";

interface HelpTooltipProps {
  content: ReactNode;
  side?: "top" | "right" | "bottom" | "left";
  className?: string;
}

export function HelpTooltip({
  content,
  side = "top",
  className,
}: HelpTooltipProps) {
  const { t: i18nT } = useI18n();
  return (
    <TooltipProvider delayDuration={150}>
      <Tooltip>
        <TooltipTrigger asChild>
          <span
            tabIndex={0}
            role="button"
            aria-label={i18nT("Show help")}
            className={cn(
              "inline-flex h-4 w-4 items-center justify-center rounded-full text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
              className,
            )}
          >
            <IconQuestionMark className="h-3.5 w-3.5" aria-hidden />
          </span>
        </TooltipTrigger>
        <TooltipContent
          side={side}
          sideOffset={6}
          className="max-w-[280px] text-xs"
        >
          {content}
        </TooltipContent>
      </Tooltip>
    </TooltipProvider>
  );
}

interface FieldLabelProps {
  children: ReactNode;
  help?: ReactNode;
  htmlFor?: string;
  className?: string;
}

export function FieldLabel({
  children,
  help,
  htmlFor,
  className,
}: FieldLabelProps) {
  const content = (
    <>
      <span>{children}</span>
      {help && <HelpTooltip content={help} />}
    </>
  );
  const classes = cn(
    "flex items-center gap-1.5 text-xs font-medium text-muted-foreground",
    className,
  );
  if (htmlFor) {
    return (
      <label htmlFor={htmlFor} className={classes}>
        {content}
      </label>
    );
  }
  return <span className={classes}>{content}</span>;
}
