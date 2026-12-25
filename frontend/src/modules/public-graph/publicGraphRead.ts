import { BASE_URL } from "@/api/client";
import { handleNetworkPreparation } from "@/api/networkPreparation";
import type { GraphResponse } from "@/modules/network-analysis/types";

export async function readPublicGraphPath<T>(path: string, init: RequestInit): Promise<T> {
  const response = await fetch(`${BASE_URL}${path}`, init);
  return handleNetworkPreparation<T>(response, path, init, readPublicGraphPath);
}

export function readPublicGraph(token: string, params: URLSearchParams, signal: AbortSignal) {
  return readPublicGraphPath<GraphResponse>(`/embeds/${encodeURIComponent(token)}/graph?${params}`, { signal });
}
