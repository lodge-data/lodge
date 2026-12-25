import {
  useId,
  useRef,
  useState,
  type InputHTMLAttributes,
} from "react";
import type { Named } from "./api";
import { cn } from "@/lib/utils";
import { defineSourceText as t } from "@/lib/i18n";

import { useFieldSuggestions } from "./fieldSuggestions";

type Props = Omit<
  InputHTMLAttributes<HTMLInputElement>,
  "value" | "onChange"
> & {
  value: string;
  onValueChange: (value: string) => void;
  choices?: Named[];
  onPick?: (value: string) => void;
};

/** Search known schema names while allowing a new property to be entered. */
export function SuggestedInput({
  value,
  onValueChange,
  choices,
  className,
  onPick,
  onKeyDown,
  onBlur,
  ...props
}: Props) {
  const fields = useFieldSuggestions();
  const options = choices ?? fields.properties;
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const listId = useId();
  const input = useRef<HTMLInputElement>(null);
  const matches = options.filter((item) =>
    `${item.id} ${item.name}`
      .toLocaleLowerCase()
      .includes(value.toLocaleLowerCase()),
  );
  const choose = (index: number) => {
    const item = matches[index];
    if (!item) return;
    if (onPick) onPick(item.id);
    else onValueChange(item.id);
    setOpen(false);
    setActive(-1);
    input.current?.focus();
  };
  return (
    <span className="relative block min-w-0 flex-1">
      <input
        {...props}
        ref={input}
        value={value}
        className={className}
        role="combobox"
        aria-autocomplete="list"
        aria-expanded={open && matches.length > 0}
        aria-controls={listId}
        aria-activedescendant={
          open && active >= 0 ? `${listId}-${active}` : undefined
        }
        autoComplete="off"
        onFocus={() => {
          setOpen(true);
          setActive(-1);
        }}
        onBlur={(event) => {
          setOpen(false);
          setActive(-1);
          onBlur?.(event);
        }}
        onChange={(event) => {
          onValueChange(event.target.value);
          setOpen(true);
          setActive(-1);
        }}
        onKeyDown={(event) => {
          if (event.key === "Escape" && open) {
            event.preventDefault();
            event.stopPropagation();
            setOpen(false);
            return;
          }
          if (
            (event.key === "ArrowDown" || event.key === "ArrowUp") &&
            matches.length
          ) {
            event.preventDefault();
            setOpen(true);
            const next =
              event.key === "ArrowDown"
                ? (active + 1) % matches.length
                : (active <= 0 ? matches.length : active) - 1;
            setActive(next);
            requestAnimationFrame(() =>
              document
                .getElementById(`${listId}-${next}`)
                ?.scrollIntoView({ block: "nearest" }),
            );
            return;
          }
          if (event.key === "Enter" && open && active >= 0) {
            event.preventDefault();
            choose(active);
            return;
          }
          onKeyDown?.(event);
        }}
      />
      {open && matches.length > 0 && (
        <span
          id={listId}
          role="listbox"
          aria-label={props["aria-label"] ?? t("Suggestions")}
          className="absolute inset-x-0 top-full z-50 mt-1 block max-h-48 overflow-y-auto rounded border bg-popover py-1 text-sm text-popover-foreground shadow-md"
        >
          {matches.map((item, index) => (
            <button
              key={item.id}
              id={`${listId}-${index}`}
              type="button"
              role="option"
              aria-selected={active === index}
              tabIndex={-1}
              className={cn(
                "block w-full px-3 py-1.5 text-left hover:bg-accent",
                active === index && "bg-accent",
              )}
              onMouseDown={(event) => event.preventDefault()}
              onClick={() => choose(index)}
            >
              {item.name}
              {item.name !== item.id && (
                <span className="ml-2 text-xs text-muted-foreground">
                  {" "}
                  {item.id}
                </span>
              )}
            </button>
          ))}
        </span>
      )}
    </span>
  );
}
