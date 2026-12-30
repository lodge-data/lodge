/** The paste shortcut on this computer, or null on a touch screen. */
export function pasteKeys(): string | null {
  if (window.matchMedia?.("(pointer: coarse)").matches) return null;
  return /Mac/i.test(navigator.userAgent) ? "⌘V" : "Ctrl+V";
}
