import { useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { ResearchComposer } from "@/modules/research-agent/ResearchComposer";
import "@/index.css";
function Harness() {
  const [input, setInput] = useState("");
  const [hidden, setHidden] = useState(true);
  const [width, setWidth] = useState(180);
  const textarea = useRef<HTMLTextAreaElement>(null);
  const upload = useRef<HTMLInputElement>(null);
  return (
    <>
      <button onClick={() => setHidden(!hidden)}>Toggle chat</button>
      <button onClick={() => setWidth(800)}>Widen chat</button>
      <button
        onClick={() =>
          setInput("A draft that wraps over many lines. ".repeat(12))
        }
      >
        Fill draft
      </button>
      <button onClick={() => setInput("")}>Clear draft</button>
      <div style={{ display: hidden ? "none" : "block", width }}>
        <ResearchComposer
          centered={false}
          projectId="fixture-project"
          input={input}
          setInput={setInput}
          isStreaming={false}
          isStopping={false}
          pendingUrlConversationLoad={false}
          uploadingBuildAsset={false}
          canAttachBuildContext
          canSubmitPrompt={Boolean(input)}
          queuedPrompts={[]}
          setQueuedPrompts={() => {}}
          composerAttachments={[]}
          uploadInputRef={upload}
          composerRef={textarea}
          showSlashCommands={false}
          slashCommandMatches={[]}
          selectedSlashCommandIndex={0}
          setSelectedSlashCommandIndex={() => {}}
          fillSlashCommand={() => {}}
          attachBuildContextFiles={() => {}}
          removeComposerAttachment={() => {}}
          handleSubmit={(event) => event.preventDefault()}
          handleKeyDown={() => {}}
          onStop={() => {}}
        />
      </div>
    </>
  );
}
createRoot(document.getElementById("root")!).render(<Harness />);
