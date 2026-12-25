import { subscribeAuthBoundary } from "@/lib/authBoundary";

/** Invalidates short-lived reads when credentials, branch, transport or writes change. */
let revision = 0;
let contextRevision = 0;
export function apiReadScope(): number {
  return revision;
}
export function invalidateApiReads(): void {
  revision += 1;
}
/** Stable request identity; ordinary writes only invalidate reads. */
export function apiContextScope(): number {
  return contextRevision;
}
export function invalidateApiContext(): void {
  contextRevision += 1;
  invalidateApiReads();
}
subscribeAuthBoundary(invalidateApiContext);
