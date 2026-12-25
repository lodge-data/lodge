import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { ResearchChatControls } from "./ResearchChatControls";

function render({ tabsOpen }: { tabsOpen: boolean }) {
  return renderToStaticMarkup(
    <ResearchChatControls
      centered={false}
      disabled={false}
      tabsOpen={tabsOpen}
      pickerOpen={false}
      hasConversation
      hasMessages
      onClear={vi.fn()}
      onOpenPicker={vi.fn()}
      onClose={vi.fn()}
    />,
  );
}

describe("ResearchChatControls", () => {
  it("keeps reset, close-agent, and open-workspace controls available without a workspace", () => {
    const markup = render({ tabsOpen: false });

    expect(markup).not.toContain('aria-label="Open Library"');
    expect(markup).toContain('aria-label="Clear chat context"');
    expect(markup).toContain('aria-label="Close agent panel"');
    expect(markup).toContain('aria-label="Open workspace pane"');
  });

  it("hides the workspace opener once a workspace is open", () => {
    const markup = render({ tabsOpen: true });

    expect(markup).not.toContain('aria-label="Open Library"');
    expect(markup).toContain('aria-label="Clear chat context"');
    expect(markup).toContain('aria-label="Close agent panel"');
    expect(markup).not.toContain('aria-label="Open workspace pane"');
  });
});
