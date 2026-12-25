import type { ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { LightweightTooltip } from "@/components/ui/lightweight-tooltip";
import { cn } from "@/lib/utils";

type ButtonProps = React.ComponentProps<typeof Button>;

interface CompactIconButtonProps extends Omit<
  ButtonProps,
  "children" | "aria-label" | "title"
> {
  label: string;
  tooltip?: ReactNode;
  children: ReactNode;
  wrapperClassName?: string;
}

export function CompactIconButton({
  label,
  tooltip,
  children,
  size = "icon-xs",
  variant = "ghost",
  wrapperClassName,
  ...props
}: CompactIconButtonProps) {
  const button = (
    <Button
      {...props}
      variant={variant}
      size={size}
      aria-label={label}
    >
      {children}
    </Button>
  );
  const trigger = props.disabled ? (
    <span className={cn("inline-flex", wrapperClassName)}>{button}</span>
  ) : (
    button
  );

  return (
    <LightweightTooltip label={tooltip ?? label}>{trigger}</LightweightTooltip>
  );
}
