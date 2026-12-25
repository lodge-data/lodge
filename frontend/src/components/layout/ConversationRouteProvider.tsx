import type { ReactNode } from "react";
import { ConversationsProvider } from "@/providers/ConversationsProvider";

export default function ConversationRouteProvider({
  children,
  initialLoad,
}: {
  children: ReactNode;
  initialLoad: "eager" | "manual";
}) {
  return (
    <ConversationsProvider initialLoad={initialLoad}>
      {children}
    </ConversationsProvider>
  );
}
