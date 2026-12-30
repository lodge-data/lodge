import { Suspense, lazy, useEffect, useRef, type MouseEvent, type RefObject } from "react";

import type { ChatMessage } from "@/hooks/useResearchStream";
import type { ApprovalChoice } from "@/modules/research-agent/approvalsApi";
import { streamingAssistantIndex } from "@/modules/research-agent/steeringPlacement";

const MessageBubble = lazy(() =>
  import("@/modules/research-agent/ChatMessageBubble").then((module) => ({
    default: module.MessageBubble,
  })),
);

const NEAR_END_PX = 48;

/** Keeps the newest step in view until the reader scrolls up, and again once they
 * come back down. It watches the content's height, so steps that load late count. */
function useFollow(box: RefObject<HTMLDivElement | null>, content: RefObject<HTMLDivElement | null>) {
  useEffect(() => {
    const view = box.current;
    if (!view || !content.current) return;
    let following = true;
    let before = view.scrollTop;
    const onScroll = () => {
      const left = view.scrollHeight - view.scrollTop - view.clientHeight;
      if (view.scrollTop < before) following = false;
      if (left <= NEAR_END_PX) following = true;
      before = view.scrollTop;
    };
    const observer = new ResizeObserver(() => {
      if (following) view.scrollTop = view.scrollHeight;
    });
    observer.observe(content.current);
    observer.observe(view);
    view.addEventListener("scroll", onScroll, { passive: true });
    return () => {
      observer.disconnect();
      view.removeEventListener("scroll", onScroll);
    };
  }, [box, content]);
}

/** The conversation as the chat in Lodge shows it: every message and every step. */
export function BuildTranscript({
  projectId,
  messages,
  working,
  onDecide,
}: {
  projectId: string;
  messages: ChatMessage[];
  working: boolean;
  onDecide: (requestId: string, choice: ApprovalChoice) => Promise<void>;
}) {
  const box = useRef<HTMLDivElement>(null);
  const content = useRef<HTMLDivElement>(null);
  useFollow(box, content);
  const streaming = streamingAssistantIndex(messages);

  // A link opens beside this page, so nobody loses their build by following one.
  const openBeside = (event: MouseEvent) => {
    const link = (event.target as Element).closest("a[href]");
    if (!(link instanceof HTMLAnchorElement)) return;
    event.preventDefault();
    event.stopPropagation();
    window.open(link.href, "_blank", "noopener");
  };

  return (
    <div ref={box} className="lw-chat dark text-foreground" onClickCapture={openBeside}>
      <div ref={content}>
        <Suspense fallback={null}>
          {messages.map((message, index) => (
            <MessageBubble
              key={message.id}
              message={message}
              projectId={projectId}
              onDecideApproval={onDecide}
              canAct={false}
              openWhileWorking
              isStreamingThis={working && index === streaming}
            />
          ))}
        </Suspense>
      </div>
    </div>
  );
}
