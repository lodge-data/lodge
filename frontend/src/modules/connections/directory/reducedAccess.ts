import { ApiRequestError } from "@/api/response";
import type { ConnectorTypeSpec } from "@/api/types";
import { defineSourceText } from "@/lib/i18n";
import { changeCapabilities } from "./connectorCapabilities";

/** What a source loses on a login that can do less, as a reduced-access
 *  refusal names it (`background` or `action:<name>`). */
export function lostLabel(
  lost: string,
  spec: ConnectorTypeSpec | undefined,
): string {
  if (lost === "background")
    return defineSourceText(
      "Scheduled pipelines someone else owns would stop syncing it: this login can't run unattended for them.",
    );
  const action = lost.replace(/^action:/, "");
  const label = spec ? changeCapabilities(spec, [action])[0]?.label : undefined;
  return defineSourceText("No longer allowed: {value0}", {
    value0: label ?? action,
  });
}

/** What a switch would lose, when ``reason`` is the server's reduced-access
 *  refusal (409 ``{reason: "reduced_access", lost}``); null for any other error. */
export function reducedAccessLost(reason: unknown): string[] | null {
  if (!(reason instanceof ApiRequestError)) return null;
  const detail = reason.rawDetail as { reason?: unknown; lost?: unknown } | null | undefined;
  if (detail?.reason !== "reduced_access" || !Array.isArray(detail.lost)) return null;
  return detail.lost.map(String);
}
