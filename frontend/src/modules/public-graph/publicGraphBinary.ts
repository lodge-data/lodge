import { BASE_URL } from "@/api/client";
import { defineSourceText } from "@/lib/i18n";
import {
  parseNetworkBinaryGraphPacked,
  type PackedNetworkBinaryGraph,
} from "@/modules/network-analysis/network-binary-format";

export async function fetchPublicBinaryGraph(
  token: string,
  mode: "overview" | "full",
  signal: AbortSignal,
): Promise<PackedNetworkBinaryGraph> {
  const response = await fetch(
    `${BASE_URL}/embeds/${encodeURIComponent(token)}/graph/binary?mode=${mode}`,
    { signal },
  );
  if (!response.ok) {
    throw new Error(
      response.status === 409
        ? defineSourceText("The graph is refreshing. Try again shortly.")
        : defineSourceText("This public graph is unavailable."),
    );
  }
  return parseNetworkBinaryGraphPacked(await response.arrayBuffer());
}
