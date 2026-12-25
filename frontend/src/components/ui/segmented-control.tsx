import { useRef, type ComponentType, type KeyboardEvent } from "react";
import { IconCheck } from "@tabler/icons-react";
import { LightweightTooltip } from "@/components/ui/lightweight-tooltip";
import { cn } from "@/lib/utils";

export interface SegmentedOption<T extends string | boolean> {
  value: T;
  /** Accessible name and tooltip. */
  label: string;
  icon: ComponentType<{ size?: number }>;
}

/**
 * A small radio group drawn as one pill, such as the list and grid layout
 * toggle. Arrow keys move the choice, as in a native radio group.
 */
export function SegmentedControl<T extends string | boolean>({
  label,
  value,
  options,
  onChange,
  className,
}: {
  label: string;
  value: T;
  options: SegmentedOption<T>[];
  onChange: (value: T) => void;
  className?: string;
}) {
  const group = useRef<HTMLDivElement>(null);
  const move = (event: KeyboardEvent, index: number) => {
    const step =
      event.key === "ArrowRight" || event.key === "ArrowDown"
        ? 1
        : event.key === "ArrowLeft" || event.key === "ArrowUp"
          ? -1
          : 0;
    if (!step) return;
    event.preventDefault();
    const next = (index + step + options.length) % options.length;
    onChange(options[next].value);
    const radios =
      group.current?.querySelectorAll<HTMLButtonElement>('[role="radio"]');
    radios?.[next]?.focus();
  };
  return (
    <div
      ref={group}
      role="radiogroup"
      aria-label={label}
      className={cn(
        "flex h-9 shrink-0 overflow-hidden rounded-full border",
        className,
      )}
    >
      {options.map((option, index) => {
        const checked = option.value === value;
        return (
          <LightweightTooltip key={String(option.value)} label={option.label}>
            <button
              type="button"
              role="radio"
              aria-checked={checked}
              aria-label={option.label}
              tabIndex={checked ? 0 : -1}
              className={cn(
                "flex h-full items-center gap-1 px-3 transition-colors duration-150 @max-[900px]:px-2.5 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
                checked
                  ? "bg-surface-active text-primary"
                  : "text-muted-foreground hover:bg-surface-hover",
                index > 0 && "border-l",
              )}
              onClick={() => onChange(option.value)}
              onKeyDown={(event) => move(event, index)}
            >
              {checked && (
                <IconCheck size={14} className="@max-[900px]:hidden" />
              )}
              <option.icon size={18} />
            </button>
          </LightweightTooltip>
        );
      })}
    </div>
  );
}
