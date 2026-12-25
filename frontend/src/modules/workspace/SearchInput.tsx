import { useEffect, useRef, useState } from "react";
import { ShellSearchIcon, ShellXIcon } from "@/components/layout/ShellIcons";
import { cn, FOCUS_WITHIN_RING } from "@/lib/utils";
import { useI18n } from "@/lib/i18n";

interface SearchInputProps {
  value: string;
  /** Called after the user has stopped typing for ``debounceMs``. */
  onCommit: (next: string) => void;
  placeholder?: string;
  /** Pressing this key (default ``"/"``) anywhere on the page focuses
   * the input, like the rest of the app's command-bar pattern. */
  hotkey?: string;
  className?: string;
  /** Milliseconds to wait after the last keystroke before firing
   * ``onCommit``. 200ms feels responsive without spamming the server
   * mid-type. */
  debounceMs?: number;
}

/** Workbench-style search input with a global hotkey + debounced commit.
 *
 * Local input state is held internally so the user can type freely
 * without round-tripping every keystroke. The committed value flows up
 * through ``onCommit`` and the parent typically writes it to the URL
 * — when an external value change comes back in (browser back, saved
 * view), this component reflects it.
 */
export function SearchInput({
  value,
  onCommit,
  placeholder,
  hotkey = "/",
  className,
  debounceMs = 200,
}: SearchInputProps) {
  const { t: i18nT } = useI18n();
  const placeholderText = placeholder ?? i18nT("Search by name…");
  const [draftState, setDraftState] = useState({
    draft: value,
    committed: value,
  });
  const inputRef = useRef<HTMLInputElement | null>(null);
  const timerRef = useRef<number | null>(null);
  const draft = draftState.committed === value ? draftState.draft : value;

  // Debounced commit. Cancel any pending timer when the draft changes,
  // and only commit when the trimmed value actually differs from the
  // last commit so a punctuation edit that lands back on the original
  // value doesn't refetch.
  useEffect(() => {
    if (timerRef.current !== null) window.clearTimeout(timerRef.current);
    const next = draft.trim();
    if (next === value.trim()) return;
    timerRef.current = window.setTimeout(() => {
      onCommit(next);
    }, debounceMs);
    return () => {
      if (timerRef.current !== null) window.clearTimeout(timerRef.current);
    };
  }, [draft, debounceMs, onCommit, value]);

  // Global ``/`` hotkey, suppressed when the user is already typing
  // somewhere editable so it never steals a real keystroke.
  useEffect(() => {
    function handler(e: KeyboardEvent) {
      if (e.key !== hotkey) return;
      const target = e.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.isContentEditable)
      ) {
        return;
      }
      e.preventDefault();
      inputRef.current?.focus();
      inputRef.current?.select();
    }
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [hotkey]);

  const handleClear = () => {
    setDraftState({ draft: "", committed: value });
    onCommit("");
    inputRef.current?.focus();
  };

  return (
    <div
      className={cn(
        "border-border bg-background relative flex h-8 items-center gap-2 rounded-md border px-2 text-sm transition-colors",
        FOCUS_WITHIN_RING,
        className,
      )}
    >
      <ShellSearchIcon
        className="text-muted-foreground h-3.5 w-3.5 shrink-0"
        aria-hidden
      />
      <input
        ref={inputRef}
        type="text"
        value={draft}
        onChange={(e) =>
          setDraftState({ draft: e.target.value, committed: value })
        }
        onKeyDown={(e) => {
          if (e.key === "Escape") {
            e.preventDefault();
            handleClear();
            inputRef.current?.blur();
          }
        }}
        placeholder={placeholderText}
        aria-label={i18nT("Search artifacts")}
        data-testid="workspace-search-input"
        className="placeholder:text-muted-foreground/70 min-w-0 flex-1 bg-transparent outline-none"
      />
      {draft && (
        <button
          type="button"
          onClick={handleClear}
          aria-label={i18nT("Clear search")}
          data-testid="workspace-search-clear"
          className="text-muted-foreground hover:text-foreground shrink-0"
        >
          <ShellXIcon className="h-3.5 w-3.5" />
        </button>
      )}
      <kbd
        className={cn(
          "border-border text-muted-foreground/70 hidden items-center rounded border px-1 text-caption font-mono sm:inline-flex",
          draft && "hidden",
        )}
        aria-hidden
      >
        {hotkey}
      </kbd>
    </div>
  );
}
