import { apiFetchStream } from "@/api/client";
import { handleResponse } from "@/api/response";

export interface AvailableHistory<T> {
  items: T[];
  missingEvidence: number;
  /** Entries the server had no time to verify yet; ask again to see them. */
  pendingVerification: number;
  /** Entries left out because this person may not open their original inputs. */
  restricted: number;
}

function historyCount(response: Response, name: "Missing" | "Pending" | "Restricted"): number {
  const value = Number(response.headers.get(`X-Lodge-${name}-History-Count`) ?? "0");
  if (!Number.isSafeInteger(value) || value < 0) {
    throw new Error("Model history returned invalid verification counts.");
  }
  return value;
}

export async function fetchAvailableHistory<T>(
  modelId: string,
  kind: "runs" | "versions" | "releases",
  page?: { limit: number; offset?: number },
): Promise<AvailableHistory<T>> {
  const paging = page ? `&limit=${page.limit}${page.offset ? `&offset=${page.offset}` : ""}` : "";
  const response = await apiFetchStream(
    `/models/${modelId}/${kind}?available_only=true${paging}`,
  );
  const items = await handleResponse<T[]>(response);
  return {
    items,
    missingEvidence: historyCount(response, "Missing"),
    pendingVerification: historyCount(response, "Pending"),
    restricted: historyCount(response, "Restricted"),
  };
}

class HistoryChangedError extends Error {}

async function fetchRunHistorySnapshot<T extends { id: string }>(
  modelId: string,
): Promise<AvailableHistory<T>> {
  const limit = 20;
  const items = new Map<string, T>();
  let missingEvidence = 0;
  let pendingVerification = 0;
  let restricted = 0;
  for (let offset = 0; ; offset += limit) {
    const page = await fetchAvailableHistory<T>(modelId, "runs", { limit, offset });
    const count = page.items.length + page.missingEvidence + page.pendingVerification + page.restricted;
    if (count > limit) {
      throw new Error("Model run history returned an invalid page.");
    }
    for (const item of page.items) {
      if (items.has(item.id)) throw new HistoryChangedError("Model run history changed while loading. Refresh to try again.");
      items.set(item.id, item);
    }
    missingEvidence += page.missingEvidence;
    pendingVerification += page.pendingVerification;
    restricted += page.restricted;
    if (count < limit) return { items: [...items.values()], missingEvidence, pendingVerification, restricted };
  }
}

/** Read every run page, retrying if a newly inserted run shifted the offsets. */
export async function fetchAllRunHistory<T extends { id: string }>(
  modelId: string,
): Promise<AvailableHistory<T>> {
  for (let attempt = 0; ; attempt += 1) {
    try {
      return await fetchRunHistorySnapshot<T>(modelId);
    } catch (error) {
      if (!(error instanceof HistoryChangedError) || attempt >= 2) throw error;
    }
  }
}
