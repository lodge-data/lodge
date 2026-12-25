import { createRef } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import { ResearchComposer } from "./ResearchComposer";

function renderStreamingComposer(input: string) {
  return renderToStaticMarkup(
    <ResearchComposer
      centered={false}
      projectId="project-1"
      input={input}
      setInput={vi.fn()}
      isStreaming
      isStopping={false}
      pendingUrlConversationLoad={false}
      uploadingBuildAsset={false}
      canAttachBuildContext
      canSubmitPrompt={Boolean(input)}
      queuedPrompts={[]}
      setQueuedPrompts={vi.fn()}
      composerAttachments={[]}
      uploadInputRef={createRef<HTMLInputElement>()}
      composerRef={createRef<HTMLTextAreaElement>()}
      showSlashCommands={false}
      slashCommandMatches={[]}
      selectedSlashCommandIndex={0}
      setSelectedSlashCommandIndex={vi.fn()}
      fillSlashCommand={vi.fn()}
      attachBuildContextFiles={vi.fn()}
      removeComposerAttachment={vi.fn()}
      handleSubmit={vi.fn()}
      handleKeyDown={vi.fn()}
      onStop={vi.fn()}
    />,
  );
}

describe("ResearchComposer live run controls", () => {
  it("keeps an explicit stop action visible while the agent runs", () => {
    const html = renderStreamingComposer("");

    expect(html).toContain("Stop agent");
    expect(html).toContain("Message the running agent...");
    expect(html).toMatch(
      /<button[^>]*disabled=""[^>]*title="Applies changes without asking\."/,
    );
  });

  it("lets the operator send guidance without hiding stop", () => {
    const html = renderStreamingComposer("Use the canonical row role");

    expect(html).toContain("Stop agent");
    expect(html).toContain('aria-label="Send guidance"');
  });
});
