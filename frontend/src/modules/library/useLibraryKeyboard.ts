import { useEffect, useRef } from "react";
import type { LibraryItem } from "./api";
import type { LibraryCommand } from "./LibraryItemMenu";
import { itemKey } from "./selection";

export function useLibraryKeyboard({
  root,
  items,
  focused,
  selected,
  setFocused,
  setSelected,
  select,
  command,
  undo,
  redo,
  paste,
  copy,
  toggleGrid,
  toggleDetails,
  toggleDensity,
  create,
  help,
  disabled,
}: {
  root: React.RefObject<HTMLElement | null>;
  items: LibraryItem[];
  focused: string | null;
  selected: Set<string>;
  setFocused: (key: string) => void;
  setSelected: (keys: Set<string>) => void;
  select: (
    item: LibraryItem,
    event: { shiftKey: boolean; metaKey: boolean; ctrlKey: boolean },
  ) => void;
  command: (command: LibraryCommand) => void;
  undo: () => void;
  redo: () => void;
  paste: (shortcut?: boolean) => void;
  copy: (cut: boolean) => void;
  toggleGrid: () => void;
  toggleDetails: () => void;
  toggleDensity: () => void;
  create: (kind: string) => void;
  help: () => void;
  disabled: boolean;
}) {
  const chord = useRef<{ key: string; at: number } | null>(null);
  const letters = useRef({ value: "", at: 0 });
  useEffect(() => {
    const focus = (selector: string) =>
      root.current?.querySelector<HTMLElement>(selector)?.focus();
    const keydown = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement;
      if (
        disabled ||
        target.closest(
          "input,textarea,select,[contenteditable=true],[role=dialog],[role=menu]",
        )
      )
        return;
      if (
        root.current &&
        !root.current.contains(target) &&
        target !== document.body
      )
        return;
      const key = event.key.toLowerCase(),
        mod = event.metaKey || event.ctrlKey;
      const handled = (action: () => void) => {
        event.preventDefault();
        action();
      };
      const previous = chord.current;
      chord.current = null;
      if (previous && Date.now() - previous.at < 1500) {
        if (previous.key === "g") {
          const places: Record<string, string> = {
            n: "[data-library-tree] button",
            f: "[data-library-tree] button",
            i: "[role=grid]",
            c: "[role=grid]",
            d: "[data-library-details] button",
            t: "[role=toolbar] button",
            a: "[data-library-transfers] button",
            u: "[data-library-upload] button",
            k: "[data-library-status]",
          };
          if (places[key]) return handled(() => focus(places[key]));
        }
        if (previous.key === "v") {
          if (key === "l") return handled(toggleGrid);
          if (key === "d" || key === "a") return handled(toggleDetails);
        }
        if (previous.key === "c")
          return handled(() =>
            create(
              (
                {
                  f: "folder",
                  u: "upload",
                  i: "upload-folder",
                  t: "document_workspace",
                  p: "app",
                  s: "spreadsheet",
                  d: "network",
                  o: "workflow_automation",
                } as Record<string, string>
              )[key] ?? "menu",
            ),
          );
        if (previous.key === "t" && key === "q") return handled(toggleDensity);
      }
      if (event.altKey && ["g", "v", "c", "t"].includes(key))
        return handled(() => {
          chord.current = { key, at: Date.now() };
        });
      if (
        event.ctrlKey &&
        !event.metaKey &&
        !event.altKey &&
        key === "c" &&
        navigator.platform.includes("Mac")
      )
        return handled(() => {
          chord.current = { key: "c", at: Date.now() };
        });
      if (key === "/")
        return handled(mod ? help : () => focus("[data-library-search]"));
      if (key === "?" || (mod && key === "/")) return handled(help);
      if (mod && key === "a")
        return handled(() => setSelected(new Set(items.map(itemKey))));
      if (mod && key === "z") return handled(event.shiftKey ? redo : undo);
      if (mod && key === "y") return handled(redo);
      if (mod && key === "x") return handled(() => copy(true));
      if (mod && key === "c" && !event.shiftKey)
        return handled(() => copy(false));
      if (mod && key === "v") return handled(() => paste(event.shiftKey));
      if (mod && event.shiftKey && key === "c")
        return handled(() => command("copy-name"));
      if (mod && event.altKey) {
        const action = (
          {
            a: "share",
            m: "move",
            s: "star",
            r: "shortcut",
            l: "copy-link",
          } as const
        )[key as "a"];
        if (action) return handled(() => command(action));
      }
      if (event.altKey && key === "n") return handled(() => create("menu"));
      if (event.altKey && key === "r")
        return handled(() => focus("[data-library-sort]"));
      if (key === "escape") return handled(() => setSelected(new Set()));
      if (key === "f2") return handled(() => command("rename"));
      if (key === "delete" || key === "backspace" || key === "#")
        return handled(() => command("trash"));
      if (key === "enter")
        return handled(() => command(mod ? "open-tab" : "open"));
      if (event.shiftKey && key === " ")
        return handled(() => {
          const item = items.find((item) => itemKey(item) === focused);
          if (item)
            select(item, { shiftKey: false, metaKey: true, ctrlKey: false });
        });
      if ((event.shiftKey && key === "f10") || (event.altKey && key === "a"))
        return handled(() => focus("[data-library-actions]"));
      if (
        [
          "arrowup",
          "arrowdown",
          "arrowleft",
          "arrowright",
          "home",
          "end",
        ].includes(key)
      )
        return handled(() => {
          if (!items.length) return;
          const index = items.findIndex((item) => itemKey(item) === focused);
          const columns = Number(
            root.current?.querySelector<HTMLElement>("[role=grid]")?.dataset
              .columns ?? 1,
          );
          const delta =
            key === "arrowup"
              ? -columns
              : key === "arrowdown"
                ? columns
                : key === "arrowleft"
                  ? -1
                  : 1;
          const next =
            key === "home"
              ? 0
              : key === "end"
                ? items.length - 1
                : Math.max(
                    0,
                    Math.min(items.length - 1, index < 0 ? 0 : index + delta),
                  );
          const item = items[next];
          setFocused(itemKey(item));
          if (!mod)
            select(item, {
              shiftKey: event.shiftKey,
              metaKey: false,
              ctrlKey: false,
            });
        });
      if (
        !mod &&
        !event.altKey &&
        event.key.length === 1 &&
        /\S/.test(event.key)
      ) {
        const now = Date.now();
        letters.current = {
          value:
            (now - letters.current.at < 750 ? letters.current.value : "") + key,
          at: now,
        };
        const index = items.findIndex((item) => itemKey(item) === focused);
        const ordered = [
          ...items.slice(index + 1),
          ...items.slice(0, index + 1),
        ];
        const found = ordered.find((item) =>
          item.name.toLocaleLowerCase().startsWith(letters.current.value),
        );
        if (found)
          handled(() => {
            setFocused(itemKey(found));
            setSelected(new Set([itemKey(found)]));
          });
      }
    };
    document.addEventListener("keydown", keydown);
    return () => document.removeEventListener("keydown", keydown);
  }, [
    root,
    items,
    focused,
    selected,
    setFocused,
    setSelected,
    select,
    command,
    undo,
    redo,
    paste,
    copy,
    toggleGrid,
    toggleDetails,
    toggleDensity,
    create,
    help,
    disabled,
  ]);
}
