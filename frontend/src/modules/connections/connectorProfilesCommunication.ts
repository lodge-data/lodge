import { defineText } from "@/lib/i18n";
import type { ConnectorProfile } from "./connectorProfiles";

export const COMMUNICATION_CONNECTOR_PROFILES: Record<string, ConnectorProfile> = {
  quo: {
    category: "communication",
    tagline: defineText("Read Quo activity and send texts or update records"),
    description: defineText(
      "Connect a Quo workspace to import the conversations, calls, messages, contacts, users, phone numbers, and tasks visible to its owner. Optionally include call transcripts and summaries. Lodge can send texts and create or update contacts and tasks and update conversation status.",
    ),
    reads: [
      defineText("Conversations, calls, and messages"),
      defineText("Contacts, users, and phone numbers"),
      defineText("Tasks"),
      defineText("Call transcripts and summaries, if enabled"),
    ],
    madeBy: "Quo",
  },
  twilio: {
    category: "communication",
    tagline: defineText("Send texts from your own Twilio account"),
    description: defineText(
      "Connect your Twilio account and Lodge can send text messages from your number. It also keeps your message history and receives delivery updates and replies. You pay Twilio directly.",
    ),
    reads: [
      defineText("Message history"),
      defineText("Delivery updates"),
      defineText("Replies from people you text"),
    ],
    madeBy: "Twilio",
  },
  whatsapp: {
    category: "communication",
    tagline: defineText("Message people on WhatsApp from your business number"),
    description: defineText(
      "Connect your WhatsApp Business number through Meta and Lodge can reply to people who message you and send your approved template messages, such as appointment reminders. It receives incoming messages and delivery updates, and stops messaging anyone who replies STOP. You pay Meta directly.",
    ),
    reads: [
      defineText("Incoming messages"),
      defineText("Delivery and read updates"),
      defineText("Approved message templates"),
      defineText("Business phone numbers"),
    ],
    madeBy: "Meta",
  },
};
