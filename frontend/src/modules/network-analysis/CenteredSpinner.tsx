/**
 * Full-pane centered spinner shown while a network graph refetches.
 * Used by both ontology and mapping panes to keep the loading visual
 * identical across data sources.
 */
export function CenteredSpinner() {
  return (
    <div className="flex h-full items-center justify-center">
      <div className="h-5 w-5 animate-spin rounded-full border-2 border-muted-foreground border-t-transparent" />
    </div>
  );
}
