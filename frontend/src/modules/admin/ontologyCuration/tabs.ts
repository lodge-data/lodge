// The curation shell that owned the tab definitions is gone (the
// Ontology Studio workspace absorbed it); this module keeps only the
// queue-count payload shape shared by the studio and the queue bodies.

export interface CurationCounts {
  facts_pending: number;
  duplicates_pending: number;
  unbound_groups: number;
  extractions_pending: number;
}
