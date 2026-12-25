/**
 * The raised "New" button at the top of a rail, as in Drive. One class so
 * every rail's create button keeps the same size, shadow and states.
 */
export const CREATE_FAB_CLASS =
  "flex h-14 items-center gap-3 rounded-2xl bg-background px-5 text-sm font-medium shadow-[0_1px_3px_rgba(0,0,0,0.18),0_4px_8px_rgba(0,0,0,0.08)] transition-shadow hover:bg-surface-hover hover:shadow-[0_2px_6px_rgba(0,0,0,0.2),0_6px_14px_rgba(0,0,0,0.1)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50 data-[state=open]:bg-muted/60 dark:bg-muted dark:hover:bg-surface-hover";
