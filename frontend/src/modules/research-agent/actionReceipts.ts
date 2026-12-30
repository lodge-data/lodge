export interface ReceiptDetail {
  label: string;
  value: string;
}

export interface ActionReceipt {
  title: string;
  status: string;
  details: ReceiptDetail[];
  target: Record<string, unknown>;
}

export function actionReceiptsFromBlocks(
  blocks: Array<{
    block: {
      type: string;
      isError?: boolean;
      result?: Record<string, unknown>;
    };
  }>,
): ActionReceipt[] {
  return blocks.flatMap(({ block }) => {
    if (block.type !== "tool_result" || block.isError || !block.result) return [];
    const receipt = parseReceipt(block.result.action_receipt);
    return receipt ? [receipt] : [];
  });
}

const BARE_ID = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;

/** The details a person can read: an id only means something to its link. */
export function readableDetails(receipt: ActionReceipt): ReceiptDetail[] {
  return receipt.details.filter((detail) => !BARE_ID.test(detail.value.trim()));
}

export function receiptHref(
  target: Record<string, unknown>,
  projectId: string,
): string | null {
  if (
    target.workspace_type !== "ontology" ||
    typeof target.workspace_id !== "string"
  ) {
    return null;
  }
  const params = new URLSearchParams();
  for (const [source, destination] of [
    ["section", "section"],
    ["tab", "tab"],
    ["entity_type", "entity_type"],
    ["relationship_type", "relationship_type"],
    ["action_type", "action_type"],
    ["run_id", "run_id"],
    ["mapping_id", "mapping_id"],
    ["contract_id", "contract_id"],
    ["rule_id", "rule_id"],
    ["source_asset_kind", "source_asset_kind"],
    ["source_asset_id", "source_asset_id"],
  ] as const) {
    const value = target[source];
    if (typeof value === "string" && value) params.set(destination, value);
  }
  return `/projects/${encodeURIComponent(projectId)}/ontology-studio/${encodeURIComponent(target.workspace_id)}?${params.toString()}`;
}

function parseReceipt(value: unknown): ActionReceipt | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const raw = value as Record<string, unknown>;
  if (typeof raw.title !== "string" || typeof raw.status !== "string") {
    return null;
  }
  const details = Array.isArray(raw.details)
    ? raw.details.flatMap((item) => {
        if (!item || typeof item !== "object" || Array.isArray(item)) return [];
        const row = item as Record<string, unknown>;
        return typeof row.label === "string" && typeof row.value === "string"
          ? [{ label: row.label, value: row.value }]
          : [];
      })
    : [];
  return {
    title: raw.title,
    status: raw.status,
    details,
    target:
      raw.target && typeof raw.target === "object" && !Array.isArray(raw.target)
        ? (raw.target as Record<string, unknown>)
        : {},
  };
}
