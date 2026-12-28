/**
 * The transport seam every shared Lodge client module is written against.
 *
 * A module here never knows how its request travels. In the App Workspace
 * sandbox the transport is the host bridge (postMessage, route allowlist,
 * project scope substituted for the `current` sentinel); in an external app
 * it is HTTP carrying an API key. Same module, same call, same result shape.
 *
 * Each module asks for the narrowest transport it can use, so a host that
 * only serves reads is not forced to implement writes it would reject.
 */

export type QueryValue = string | number | boolean | string[] | undefined;
export type Query = Record<string, QueryValue>;

// The `CURRENT_PROJECT` sentinel lives in ./ontology.ts, which is the module
// the host's path-rewrite check imports it from. One definition only: it is
// what that security check is keyed on.

/**
 * Hints about one request for whichever transport carries it. They never
 * reach the server.
 */
export interface RequestOptions {
  /** Governed Library destination, checked by the server. */
  folderId?: string;
  /** The calling app presents any approval this request creates itself, so
   *  the host must not open its own approvals dialog for it. */
  approval?: "app";
  /** The caller waits out a 429 or 503 under its own policy (summary reads),
   *  so the HTTP transport must not also retry it. The host bridge ignores it. */
  ownRetry?: true;
  /** This POST only reads (an id list too long for a query string), so the
   *  HTTP transport may retry a 503 as it would a GET. A POST without it is a
   *  write and is never repeated after a 503. The host bridge ignores it. */
  read?: true;
  /** Sent as the `Idempotency-Key` header. Only for a route that deduplicates
   *  by it (creating an operation run): a retry carrying the same key returns
   *  the original result instead of doing the work again, so the HTTP
   *  transport may also retry a 503 for it. */
  idempotencyKey?: string;
}

/** Reads only. `createOntologyReads` needs nothing more than this. */
export interface ReadTransport {
  get(path: string, query: Query): Promise<unknown>;
  /**
   * POST used as a read. Batch reads exceed practical query-string limits,
   * so the server accepts an id list in the body; nothing is mutated.
   */
  post(
    path: string,
    query: Query,
    body: unknown,
    options?: RequestOptions,
  ): Promise<unknown>;
}

/** Reads plus the verbs the mutating surfaces need. */
export interface WriteTransport extends ReadTransport {
  /** True where a request can end unanswered while Lodge still carries it out. */
  readonly timesOut?: boolean;
  patch(path: string, query: Query, body: unknown): Promise<unknown>;
}

/**
 * A response the server sends as bytes rather than JSON: the packed network
 * graph, entity avatars, stored file content.
 *
 * The two transports differ here in a way callers must not have to see. Over
 * postMessage the buffer is *transferred* -- ownership moves to the sandbox
 * and the host's copy is neutered -- while over HTTP it is an ordinary
 * response body. Modules normalize both to this shape, and anything handed
 * to app code as a URL is minted with `URL.createObjectURL` on the app's own
 * side, so the lifetime is the app's in both environments.
 */
export interface BinaryResponse {
  /**
   * The HTTP status the server answered, surfaced rather than thrown.
   *
   * Three of these responses are ordinary control flow, not failures: 202
   * means the network projection is still building, 404 means an entity has
   * no avatar, and 304 means the caller's ETag is still current. A transport
   * that threw on those would force every module to unwrap an error object
   * to find a normal answer, so `getBinary` rejects only when the request
   * itself could not be completed.
   */
  status: number;
  buffer: ArrayBuffer;
  contentType: string;
  /** Lowercased response header names to values; absent headers are null. */
  headers: Readonly<Record<string, string | null>>;
}

export interface BinaryTransport {
  getBinary(path: string, query: Query): Promise<BinaryResponse>;
}

/**
 * Stores a file the caller holds, as one multipart request. `fields` are
 * extra form fields sent beside the file (the document upload route takes
 * the project this way); the App Workspace host pins the project itself.
 */
export interface UploadTransport {
  delete(path: string, query: Query): Promise<unknown>;
  uploadPart(path: string, file: Blob, sha256: string): Promise<unknown>;
  upload(
    path: string,
    file: Blob,
    filename: string,
    fields?: Record<string, string>,
  ): Promise<unknown>;
}

/** Everything. External `createClient(...)` supplies this. */
export interface LodgeTransport
  extends WriteTransport, BinaryTransport, UploadTransport {}
