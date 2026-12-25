import { lazy, Suspense, useCallback, useEffect, useState } from "react";
import type { ReactNode } from "react";
import { CommandPaletteContext } from "./CommandPaletteContext";

const CommandPalette = lazy(() =>
  import("./CommandPalette").then((module) => ({
    default: module.CommandPalette,
  })),
);

/** Global Cmd/Ctrl-K context. Mounted once at the root so any
 * consumer can `open()` the palette and the keyboard shortcut is
 * registered once — two TopBar instances don't both register. */
export function CommandPaletteProvider({ children }: { children: ReactNode }) {
  const [isOpen, setIsOpen] = useState(false);

  const open = useCallback(() => setIsOpen(true), []);
  const close = useCallback(() => setIsOpen(false), []);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const isModK =
        (event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k";
      if (!isModK) return;
      // Cmd-K is "insert link" inside rich-text surfaces (Markdown
      // notes and editor cells) — yield only to contenteditable.
      // Plain <input>/<textarea> have no native Cmd-K binding, so
      // keep the global shortcut available from the /search page's
      // own input and any other form field.
      const active = document.activeElement as HTMLElement | null;
      if (active?.isContentEditable) return;
      event.preventDefault();
      setIsOpen((prev) => !prev);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  return (
    <CommandPaletteContext.Provider value={{ open, close, isOpen }}>
      {children}
      {isOpen ? (
        <Suspense fallback={null}>
          <CommandPalette open={isOpen} onOpenChange={setIsOpen} />
        </Suspense>
      ) : null}
    </CommandPaletteContext.Provider>
  );
}
