import { invalidateApiContext, invalidateApiReads } from "./readScope";
import { abortableWait } from "@/lib/abortableWait";
import {
  VIEW_AS_HEADER,
  VIEW_AS_UNAVAILABLE,
  endUnavailableViewAs,
} from "./viewAs";

export type ApiFetchTransport = (
  path: string,
  init: RequestInit,
) => Promise<Response>;

/**
 * A request's options, plus what its caller knows about its effect on reads.
 *
 * ``preservesReads`` marks a write that changes no answer any read returns,
 * such as a saved workspace's view settings (camera, selection, filters).
 * Every other write ends the current read scope, which clears the shared
 * entity reads and stops in-flight network-analysis polls. A view save rides
 * on every map click, so letting it end the scope refetched the open card
 * twice and cut the detail panel's read off mid-poll.
 */
export interface ApiRequestInit extends RequestInit {
  preservesReads?: boolean;
}

let transport: ApiFetchTransport | null = null;

// These reads put large id or filter lists in a POST body; they do not change
// data, so they must not invalidate reads the way a write does.
const READ_ONLY_POSTS = new Set([
  "/network/geo/structures",
  "/network/geo/object-states",
  "/network/geo/tracks",
  "/ontology/entities/page",
  "/ontology/entities/batch",
  "/ontology/entities/relationships/batch",
  "/ontology/entities/timeseries-snapshot/batch",
  "/ontology/relationships/traverse",
  "/ontology/identifiers/resolve",
  "/ontology/dependencies",
]);

export function setApiFetchTransport(next: ApiFetchTransport | null): void {
  if (transport !== next) invalidateApiContext();
  transport = next;
}

/** A host transport owns its credential lifecycle; it must never fall back to cookies. */
export function hasApiFetchTransport(): boolean {
  return transport !== null;
}

/** The message of a view-as refusal in ``response``, or null for any other answer. */
async function viewAsRefusal(response: Response): Promise<string | null> {
  if (response.status !== 403 && response.status !== 410) return null;
  const body = (await response
    .clone()
    .json()
    .catch(() => null)) as {
    detail?: { code?: unknown; message?: unknown };
  } | null;
  const detail = body?.detail;
  if (detail?.code !== VIEW_AS_UNAVAILABLE) return null;
  return typeof detail.message === "string" ? detail.message : "";
}

function sendOnce(
  baseUrl: string,
  path: string,
  init: RequestInit,
): Promise<Response> {
  return transport ? transport(path, init) : fetch(`${baseUrl}${path}`, init);
}

/** Retries a busy server allows a read, and the longest wait honoured. */
const BUSY_RETRIES = 2;
const BUSY_MAX_WAIT_MS = 5_000;

/** The wait a 503 asks for in ``Retry-After`` (whole seconds), or null when
 *  the answer is not "busy, try again": a 503 without the header is an
 *  outage, not shed load, and is not retried. Neither is one that names a
 *  longer wait than a read is held for: work is running in the background,
 *  and the caller can say so now and ask again later. */
function busyWaitMs(response: Response): number | null {
  if (response.status !== 503) return null;
  const header = response.headers.get("Retry-After");
  if (header === null || !/^\d+$/.test(header.trim())) return null;
  const waitMs = Number(header) * 1_000;
  return waitMs <= BUSY_MAX_WAIT_MS ? waitMs : null;
}

/** ``ms`` spread by up to a quarter either way, so the clients one busy
 *  replica refused at once do not all come back at the same instant. */
function jittered(ms: number): number {
  return ms * (0.75 + Math.random() * 0.5);
}

/** The answer to ``init``. A read the server refused because it was busy
 *  (503 with ``Retry-After``, sent by an API replica near its memory limit)
 *  is asked again after the wait it named, twice at most. A write is never
 *  sent twice. */
async function send(
  baseUrl: string,
  path: string,
  init: RequestInit,
): Promise<Response> {
  const method = (init.method ?? "GET").toUpperCase();
  const idempotent = method === "GET" || method === "HEAD";
  let response = await sendOnce(baseUrl, path, init);
  for (let attempt = 0; idempotent && attempt < BUSY_RETRIES; attempt += 1) {
    const waitMs = busyWaitMs(response);
    if (waitMs === null) break;
    // Release the refused answer's connection before waiting on it.
    void response.body?.cancel();
    await abortableWait(jittered(waitMs), init.signal);
    response = await sendOnce(baseUrl, path, init);
  }
  return response;
}

/** The answer to ``init``, asked of the server again when the browser
 * answered from its cache with a view-as refusal the request never asked
 * for. Such an answer was kept from an earlier view-as request to the same
 * address, before the server told browsers not to keep API answers, and it
 * would otherwise keep refusing the signed-in person's own reads. */
async function answered(
  baseUrl: string,
  path: string,
  init: RequestInit,
  response: Response,
): Promise<Response> {
  const refusal = await viewAsRefusal(response);
  if (refusal === null) return response;
  const viewedAs = new Headers(init.headers).get(VIEW_AS_HEADER);
  if (viewedAs) {
    endUnavailableViewAs(viewedAs, refusal);
    return response;
  }
  // Only a read can come from the cache, and only a read is safe to send twice.
  const method = (init.method ?? "GET").toUpperCase();
  if (init.cache === "reload" || !["GET", "HEAD"].includes(method))
    return response;
  return send(baseUrl, path, { ...init, cache: "reload" });
}

export function requestApi(
  baseUrl: string,
  path: string,
  { preservesReads = false, ...init }: ApiRequestInit,
): Promise<Response> {
  const method = (init.method ?? "GET").toUpperCase();
  const writes =
    !preservesReads &&
    !["GET", "HEAD"].includes(method) &&
    !(method === "POST" && READ_ONLY_POSTS.has(path.split("?", 1)[0]));
  if (writes) invalidateApiReads();
  return send(baseUrl, path, init)
    .then((response) => answered(baseUrl, path, init, response))
    .then((response) => {
      if (response.status === 401 || response.status === 403)
        invalidateApiReads();
      return response;
    })
    .finally(() => {
      if (writes) invalidateApiReads();
    });
}
