import type { ChatMessage } from "@/hooks/useResearchStream";

/** Where a steering interjection sits in the live transcript, and which
 *  bubble is still streaming once one is there.
 *
 *  Shared by the stream hook (which inserts the message) and the chat panel
 *  (which decides where the streaming affordance goes) because the placement
 *  is only right if both agree. They used to disagree by construction: the
 *  hook spliced the interjection in above the streaming assistant bubble,
 *  while the panel treated the final index as the streaming one.
 */

/** Append a steering interjection where it was sent -- at the bottom.
 *
 *  The earlier behavior spliced it above the streaming assistant bubble, on
 *  the reasoning that a reload would show it there. That stopped being true
 *  once the assistant row began to be written mid-turn and stamped with the
 *  turn's start: every steer now sorts after it. It also read as a bug on its
 *  own terms, since a message the operator had just typed appeared above
 *  content that was on screen before they typed it.
 */
export function placeSteeringMessage(
  messages: ChatMessage[],
  steering: ChatMessage,
): ChatMessage[] {
  return [...messages, steering];
}

/** Index of the assistant turn that is still streaming, or -1.
 *
 *  The last *assistant* message, not the last message outright: a steering
 *  interjection is appended below the running turn, and keying off the final
 *  index would move the streaming affordance onto the operator's own message
 *  and strip it from the turn that is actually running.
 */
export function streamingAssistantIndex(messages: ChatMessage[]): number {
  for (let index = messages.length - 1; index >= 0; index--) {
    if (messages[index].role === "assistant") return index;
  }
  return -1;
}

const PLACED = /-steer(-\d+)?$/;

/** The saved copy of an interjection that has no place in the turn yet, or -1.
 *
 *  Reloading mid-turn loads the interjection as its own row, because the turn
 *  that took it in is still being streamed. That stream then says where it
 *  belongs, so the loose copy has to go or the same message shows twice.
 */
function savedSteeringIndex(messages: ChatMessage[], text: string): number {
  return messages.findLastIndex((message) => {
    const block = message.blocks[0];
    return (
      message.steering === "delivered" &&
      !PLACED.test(message.id) &&
      block?.type === "text" &&
      block.text === text
    );
  });
}

/** Settle a steering interjection once the running loop has taken it in, and
 *  open a fresh assistant bubble underneath it.
 *
 *  Appending the interjection alone was not enough: the assistant bubble it
 *  was sent to kept growing *above* it, so the operator's message slid to the
 *  bottom of a turn that went on without it. What they wanted was for the
 *  message to stay where they put it, with everything the agent said next
 *  appearing below.
 *
 *  Splitting the turn here rather than at send time is deliberate. Output
 *  between the send and the delivery was produced before the agent had read
 *  the interjection, so it belongs above: the split marks the point where the
 *  steer actually took effect, not the point where it was typed.
 *
 *  ``text`` seeds the interjection when none is on screen -- a run attached
 *  from another tab, or a reload mid-turn, has no optimistic bubble to settle.
 */
export function deliverSteering(
  messages: ChatMessage[],
  { text, assistantId }: { text: string; assistantId: string },
): ChatMessage[] {
  const pending = messages.findIndex((message) => message.steering === "sent");
  const saved = pending === -1 ? savedSteeringIndex(messages, text) : -1;
  const settled =
    pending === -1
      ? [
          ...messages.filter((_, index) => index !== saved),
          {
            id: `${assistantId}-steer`,
            role: "user" as const,
            blocks: [{ type: "text" as const, text }],
            steering: "delivered" as const,
          },
        ]
      : messages.map((message, index) =>
          index === pending
            ? { ...message, steering: "delivered" as const }
            : message,
        );
  return [...settled, { id: assistantId, role: "assistant", blocks: [] }];
}
