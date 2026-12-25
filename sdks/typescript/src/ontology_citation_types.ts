/** Operational read options and document citation types for the ontology SDK. */

export interface OperationalObjectsOptions {
  entityType?: string;
  query?: string;
  limit?: number;
  offset?: number;
  includeTypeCounts?: boolean;
  includeRelated?: boolean;
  includeLatestRun?: boolean;
}

export interface LifecycleOptions {
  historyLimit?: number;
}

/** A document passage cited for a property value. */
export interface DocumentCitation {
  documentId: string;
  documentTitle: string | null;
  /** The 1-based page the quote is on. */
  pageNumber: number | null;
  chunkId: string | null;
  /** The exact words on the page that state the value. */
  quote: string;
  /** The verifier's result for the quote on its page (status, match, when checked). */
  verification: Record<string, unknown> | null;
  recordedAt: string;
  /** Identifies the value the citation backs, to match it against the current value. */
  valueFingerprint: string | null;
}

/** The cited passages behind an entity's property values, by property name. */
export interface EntityDocumentCitations {
  properties: Record<string, DocumentCitation[]>;
  /** Citations of documents the reader may not open, left out of `properties`. */
  withheldCount: number;
  /** False when the entity has more citations than one read returns. */
  complete: boolean;
}
