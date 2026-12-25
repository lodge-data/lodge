import type { InputHTMLAttributes, Ref } from "react";
import { IconSearch, IconX } from "@tabler/icons-react";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { useDensity, type Density } from "./density-context";

const FIELD = {
  compact: "h-7 pl-7 pr-7 text-label",
  comfortable: "h-10 pl-11 pr-10 text-body",
} as const;

const ICON = {
  compact: { size: 14, className: "left-2.5" },
  comfortable: { size: 18, className: "left-3.5" },
} as const;

/** The filled pill input look, shared by search, filter and select fields. */
export const PILL_FIELD_CLASS =
  "rounded-full border border-transparent bg-muted/70 outline-none transition-colors duration-150 placeholder:text-muted-foreground hover:bg-muted focus:border-ring focus:bg-background";

export type SearchFieldProps = Omit<
  InputHTMLAttributes<HTMLInputElement>,
  "value" | "onChange" | "aria-label" | "size"
> & {
  /** Accessible name, such as "Search Library". */
  label: string;
  value: string;
  onValueChange: (value: string) => void;
  density?: Density;
  /** Classes for the wrapping label, which sizes the field. */
  className?: string;
  ref?: Ref<HTMLInputElement>;
};

/** Pill search input with a leading icon and a clear button. */
export function SearchField({
  label,
  value,
  onValueChange,
  density,
  className,
  type = "text",
  ...input
}: SearchFieldProps) {
  const { t: i18nT } = useI18n();
  const resolved = useDensity(density);
  const icon = ICON[resolved];
  return (
    <label className={cn("relative block min-w-0", className)}>
      <IconSearch
        size={icon.size}
        className={cn(
          "pointer-events-none absolute top-1/2 -translate-y-1/2 text-muted-foreground",
          icon.className,
        )}
      />
      <input
        {...input}
        type={type}
        aria-label={label}
        value={value}
        onChange={(event) => onValueChange(event.target.value)}
        className={cn(
          "w-full [&::-webkit-search-cancel-button]:appearance-none",
          PILL_FIELD_CLASS,
          FIELD[resolved],
        )}
      />
      {value && (
        <button
          type="button"
          aria-label={i18nT("Clear search")}
          className={cn(
            "absolute top-1/2 grid -translate-y-1/2 place-items-center rounded-full text-muted-foreground hover:bg-foreground/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
            resolved === "compact" ? "right-1 size-5" : "right-2 size-7",
          )}
          onClick={() => onValueChange("")}
        >
          <IconX size={resolved === "compact" ? 12 : 16} />
        </button>
      )}
    </label>
  );
}
