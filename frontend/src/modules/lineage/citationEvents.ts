export const CITATION_CHANGED_EVENT = "lodge:citation-changed";

export function emitCitationChanged(edgeId?: string): void {
  window.dispatchEvent(
    new CustomEvent(CITATION_CHANGED_EVENT, { detail: { edgeId } }),
  );
}
