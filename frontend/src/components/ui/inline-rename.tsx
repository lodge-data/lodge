import { useEffect, useRef, useState } from "react";
import { IconCheck, IconPencil, IconX } from "@tabler/icons-react";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { fieldClass } from "./field";
import { IconAction } from "./icon-action";

/** Click-to-edit text. Enter saves, Escape cancels. Replaces window.prompt. */
export function InlineRename({
  value,
  label,
  disabled,
  onSave,
  className,
}: {
  value: string;
  /** What is being renamed, such as the role's name. */
  label: string;
  disabled?: boolean;
  onSave: (next: string) => void;
  className?: string;
}) {
  const { t: i18nT } = useI18n();
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(value);
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (editing) input.current?.select();
  }, [editing]);
  if (!editing)
    return (
      <span
        className={cn(
          "group/rename inline-flex min-w-0 items-center gap-1",
          className,
        )}
      >
        <span className="truncate">{value}</span>
        {!disabled && (
          <IconAction
            label={i18nT("Rename {label}", { label })}
            size="compact"
            className="size-6 opacity-0 group-hover/rename:opacity-100 focus-visible:opacity-100"
            onClick={() => {
              setDraft(value);
              setEditing(true);
            }}
          >
            <IconPencil size={13} />
          </IconAction>
        )}
      </span>
    );
  const commit = () => {
    const next = draft.trim();
    setEditing(false);
    if (next && next !== value) onSave(next);
  };
  return (
    <span className={cn("inline-flex min-w-0 items-center gap-1", className)}>
      <input
        ref={input}
        aria-label={label}
        className={cn(fieldClass, "h-7 min-w-40")}
        value={draft}
        onChange={(event) => setDraft(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Enter") {
            event.preventDefault();
            commit();
          }
          if (event.key === "Escape") setEditing(false);
        }}
      />
      <IconAction
        label={i18nT("Save")}
        size="compact"
        className="size-6"
        onClick={commit}
      >
        <IconCheck size={14} />
      </IconAction>
      <IconAction
        label={i18nT("Cancel")}
        size="compact"
        className="size-6"
        onClick={() => setEditing(false)}
      >
        <IconX size={14} />
      </IconAction>
    </span>
  );
}
