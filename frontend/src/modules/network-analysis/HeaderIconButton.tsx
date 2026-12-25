import type { ComponentProps, ReactNode } from "react";
import { Button } from "@/components/ui/button";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";

interface HeaderIconButtonProps extends Omit<
  ComponentProps<typeof Button>,
  "children" | "title"
> {
  label: string;
  children: ReactNode;
}

export function HeaderIconButton({
  label,
  children,
  disabled,
  className,
  ...props
}: HeaderIconButtonProps) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span className="inline-flex" tabIndex={disabled ? 0 : undefined}>
          <Button
            size="icon-xs"
            variant="ghost"
            className={
              className ??
              "text-muted-foreground hover:bg-surface-hover hover:text-foreground"
            }
            aria-label={label}
            disabled={disabled}
            {...props}
          >
            {children}
          </Button>
        </span>
      </TooltipTrigger>
      <TooltipContent side="bottom" sideOffset={4}>
        {label}
      </TooltipContent>
    </Tooltip>
  );
}
