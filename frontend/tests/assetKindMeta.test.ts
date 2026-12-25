import { describe, expect, it } from "vitest";

import { sourceText } from "@/lib/i18n";
import { getAssetKindMeta } from "@/modules/workspace/assetKindMeta";

describe("getAssetKindMeta", () => {
  it("renders conversation/chat lineage nodes as conversations", () => {
    expect(sourceText(getAssetKindMeta("conversation").displayName)).toBe(
      "Conversation",
    );
    expect(sourceText(getAssetKindMeta("chat").displayName)).toBe(
      "Conversation",
    );
  });

  it("routes conversation citations back to the research chat with locator payload", () => {
    const locator = {
      message_id: "msg-123",
      claim_id: "claim-1",
      start_offset: 7,
      end_offset: 21,
    };
    const href = getAssetKindMeta("conversation").locationPath?.(
      "project-1",
      "conversation-1",
      locator,
    );

    expect(href).toBeDefined();
    expect(href).toMatch(
      /^\/projects\/project-1\/research\?conversation=conversation-1#locator=/,
    );

    const hash = href?.split("#")[1] ?? "";
    const rawLocator = new URLSearchParams(hash).get("locator");
    expect(rawLocator).not.toBeNull();
    expect(JSON.parse(rawLocator ?? "{}")).toEqual(locator);
  });

  it("aliases chat lineage nodes to the same conversation locator route", () => {
    const locator = { message_id: "msg-123", claim_id: "claim-1" };

    expect(getAssetKindMeta("chat").locationPath?.("project-1", "chat-1", locator)).toBe(
      getAssetKindMeta("conversation").locationPath?.(
        "project-1",
        "chat-1",
        locator,
      ),
    );
  });
});
