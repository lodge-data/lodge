import { defineSourceText } from "@/lib/i18n";
import { IconMaximize, IconMinimize } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

interface FullscreenGraphButtonProps {
  isFullscreen: boolean;
  onToggle: () => void;
  className?: string;
}

export function FullscreenGraphButton({
  isFullscreen,
  onToggle,
  className,
}: FullscreenGraphButtonProps) {
  const label = isFullscreen ? defineSourceText("Exit fullscreen") : defineSourceText("Fullscreen graph");
  const Icon = isFullscreen ? IconMinimize : IconMaximize;
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button
          type="button"
          variant="outline"
          size="icon-sm"
          className={cn("bg-background/95 shadow-sm", className)}
          onClick={onToggle}
          aria-label={label}
          title={label}
          data-testid="graph-fullscreen-toggle"
        >
          <Icon className="h-3.5 w-3.5" />
        </Button>
      </TooltipTrigger>
      <TooltipContent>{label}</TooltipContent>
    </Tooltip>
  );
}
