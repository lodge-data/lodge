/**
 * The full-width on/off rows in a pane's view settings panel ("Show labels",
 * "Size by connections", ...). One definition so every toggle in the panel
 * reads the same pressed state.
 */
export function viewToggleClass(pressed: boolean): string {
  return pressed
    ? "w-full rounded border selection-glass px-1.5 py-1 text-left text-[10px] font-medium text-foreground"
    : "w-full rounded border border-border px-1.5 py-1 text-left text-[10px] font-medium text-muted-foreground hover:bg-accent hover:text-foreground";
}
