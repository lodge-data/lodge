import { Separator } from "react-resizable-panels";
import { cn } from "@/lib/utils";

interface ResizeHandleProps {
  className?: string;
  id?: string;
  orientation?: "horizontal" | "vertical";
}

export function ResizeHandle({
  className,
  id,
  orientation = "horizontal",
}: ResizeHandleProps) {
  const isVertical = orientation === "vertical";

  return (
    <Separator
      id={id}
      className={cn(
        "relative bg-border hover:bg-primary data-[separator-active]:bg-primary transition-colors",
        isVertical ? "h-px" : "w-px",
        className,
      )}
    >
      <div
        className={cn(
          "absolute z-10",
          isVertical
            ? "inset-x-0 -inset-y-0.5 cursor-row-resize"
            : "inset-y-0 -inset-x-0.5 cursor-col-resize",
        )}
      />
    </Separator>
  );
}
