import type { AgentModelOption } from "./useAgentRunSettings";

/**
 * The picker's sections. When the organization's Lodge credits cover only some
 * models (``restricted``), covered models come first, then models on its own
 * keys, and the ones nothing can pay for are only counted, never offered.
 */
export function modelGroups(models: AgentModelOption[]) {
  const included = models.filter((model) => model.funding === "included");
  const ownKey = models.filter((model) => model.funding === "own_key");
  const unavailable = models.length - included.length - ownKey.length;
  return {
    included,
    ownKey,
    unavailable,
    restricted: included.length !== models.length,
    defaultModel: models.find((model) => model.is_default) ?? null,
  };
}
