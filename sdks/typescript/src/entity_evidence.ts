/**
 * Write an entity property value with the document passage that states it.
 *
 * Part of `client.operations(projectId)` and of the App Workspace
 * `@lodge/sdk`. The server verifies the quote on the cited page in the same
 * transaction as the write; a quote that is not there writes nothing and the
 * call rejects with the server's 422, which names the pages where the quote
 * does occur.
 */

import { MAX_QUOTE_CHARS } from "./assets.js";
import type { WriteTransport } from "./transport.js";

const UUID_PATTERN =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const PROPERTY_NAME_PATTERN = /^[^\s/_][^/]{0,199}$/;
const INPUT_KEYS = [
  "value",
  "documentId",
  "pageNumber",
  "quote",
  "chunkId",
  "corrects",
] as const;

export class EntityEvidenceRequestError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "EntityEvidenceRequestError";
  }
}

export interface AssertPropertyFromDocumentInput {
  /** A flat value, or one dated value `{ value, valid_from, valid_to? }`. */
  value: unknown;
  documentId: string;
  /** The 1-based page the quote is on. */
  pageNumber: number;
  /** The exact words on that page that state the value. */
  quote: string;
  /** The chunk holding the quote, when known. */
  chunkId?: string;
  /** True when the value fixes a mistake in a different value already held. */
  corrects?: boolean;
}

export interface RecordedDocumentCitation {
  document_id: string;
  document_title: string;
  page_number: number;
  chunk_id: string | null;
  quote: string;
  verification: Record<string, unknown>;
}

export interface PropertyEvidenceRecorded {
  /** The entity written; on a branch this is the branch's copy. */
  entity_id: string;
  property_name: string;
  citation: RecordedDocumentCitation;
  stored: Record<string, unknown>;
}

function invalid(message: string): never {
  throw new EntityEvidenceRequestError(message);
}

function uuid(value: unknown, name: string): string {
  if (typeof value !== "string" || !UUID_PATTERN.test(value))
    invalid(`${name} must be a UUID.`);
  return value;
}

function requestBody(
  input: AssertPropertyFromDocumentInput,
): Record<string, unknown> {
  if (!input || typeof input !== "object" || Array.isArray(input))
    invalid("assertPropertyFromDocument input must be an object.");
  for (const key of Object.keys(input))
    if (!(INPUT_KEYS as readonly string[]).includes(key))
      invalid(`Unknown assertPropertyFromDocument option: ${key}`);
  if (input.value === undefined) invalid("value is required.");
  const page = input.pageNumber;
  if (!Number.isInteger(page) || page < 1)
    invalid("pageNumber must be a whole number of 1 or more.");
  const quote = input.quote;
  if (typeof quote !== "string" || !quote.trim())
    invalid("quote must be a non-empty string.");
  if (quote.length > MAX_QUOTE_CHARS)
    invalid(`quote must be at most ${MAX_QUOTE_CHARS} characters.`);
  if (input.corrects != null && typeof input.corrects !== "boolean")
    invalid("corrects must be a boolean.");
  const body: Record<string, unknown> = {
    value: input.value,
    document_id: uuid(input.documentId, "documentId"),
    page_number: page,
    quote,
    corrects: input.corrects ?? false,
  };
  if (input.chunkId != null) body.chunk_id = uuid(input.chunkId, "chunkId");
  return body;
}

/** The entity names its project, so the write needs no project id. */
export function createEntityEvidenceWrites(transport: WriteTransport) {
  return {
    /**
     * Write `propertyName` on an entity from a verified document quote. The
     * property's provenance and the entity's citations then name the
     * document, page, chunk and quote.
     */
    async assertPropertyFromDocument(
      entityId: string,
      propertyName: string,
      input: AssertPropertyFromDocumentInput,
    ): Promise<PropertyEvidenceRecorded> {
      const id = uuid(entityId, "entityId");
      if (
        typeof propertyName !== "string" ||
        !PROPERTY_NAME_PATTERN.test(propertyName)
      )
        invalid("propertyName must name a writable property.");
      return (await transport.post(
        `/ontology/entities/${id}/properties/${encodeURIComponent(propertyName)}/document-evidence`,
        {},
        requestBody(input),
      )) as PropertyEvidenceRecorded;
    },
  };
}
