import { handleResponse } from "@/api/response";
import {
  historyQuery,
  type HistoryReader,
  type RecordBatchPage,
  type RecordSetHistory,
  type ValueHistory,
} from "@/modules/lineage/valueHistory/valueHistoryApi";
import type { PublicAppTransport } from "./publicAppBridge";

async function orHidden<T>(response: Response): Promise<T | null> {
  // A value the viewer may not read answers exactly as a missing one.
  if (response.status === 404 || response.status === 410) return null;
  return handleResponse<T>(response);
}

function post(transport: PublicAppTransport, path: string, body: unknown, signal: AbortSignal) {
  return transport.send(
    path,
    {
      method: "POST",
      signal,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    },
    true,
  );
}

/** History reads with a published app viewer's own credential, never a Lodge
 *  session: the server answers only what this viewer may see, and never who acted. */
export function publicHistoryReader(transport: PublicAppTransport): HistoryReader {
  return {
    async value(ref, cursor, signal) {
      const query = historyQuery(ref, cursor);
      if (ref.relationshipId) query.set("relationship_id", ref.relationshipId);
      else if (ref.entityId) query.set("entity_id", ref.entityId);
      return orHidden<ValueHistory>(await transport.send(`/value-history?${query}`, { signal }));
    },
    async records(entityIds, cursor, signal) {
      return orHidden<RecordSetHistory>(
        await post(transport, "/value-history/records", { entity_ids: entityIds, cursor }, signal),
      );
    },
    async batch(entityIds, key, side, offset, asOf, signal) {
      return orHidden<RecordBatchPage>(
        await post(
          transport,
          "/value-history/records/batch",
          { entity_ids: entityIds, key, side, offset, as_of: asOf },
          signal,
        ),
      );
    },
  };
}
