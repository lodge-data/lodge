export const CHAT_OPEN_SIZE = "30%";
export const CHAT_COMFORTABLE_MIN_PERCENT = 27;
export const WORKSPACE_OPEN_SIZE = "70%";
export const PANEL_ANIMATION_CLASS = "workspace-panel-animating";
export const PANEL_ANIMATION_MS = 190;

export function shouldNormalizeChatOpenPercent(percent: number): boolean {
  return !Number.isFinite(percent) || percent < CHAT_COMFORTABLE_MIN_PERCENT;
}
