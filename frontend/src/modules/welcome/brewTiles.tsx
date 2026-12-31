import { ConnectorLogo } from "@/modules/admin/connectors/ConnectorLogo";
import { AILogo } from "./AILogo";
import type { BrewTile } from "./BrewView";
import { CHAT_AIS, CODING_AIS, type WelcomeAI } from "./model";

const AIS = [...CHAT_AIS, ...CODING_AIS];
/** What circles the pot while they say what they want: things Lodge can read. */
const READABLE = ["gmail", "google_drive", "slack", "postgres_readonly", "hubspot"];

/** What is in the air at each step. */
export function brewTiles({
  stage,
  ai,
  onPick,
}: {
  stage: "pick" | "connect" | "ask" | "paste";
  ai: WelcomeAI | null;
  onPick: (ai: WelcomeAI) => void;
}): BrewTile[] {
  const joined = stage !== "pick" && stage !== "connect";
  const ais = AIS.map(
    (choice): BrewTile => ({
      id: `ai:${choice}`,
      mark: <AILogo ai={choice} />,
      role:
        stage === "pick" ? "orbit" : choice !== ai ? "gone" : joined ? "pour" : "hold",
      inside: joined,
      onClick: stage === "pick" ? () => onPick(choice) : undefined,
    }),
  );
  const around = stage === "ask" ? "orbit" : "gone";
  const examples: BrewTile[] = [
    { id: "sheet:spreadsheet", role: around, sheet: "spreadsheet" },
    ...READABLE.slice(0, 3).map(
      (type): BrewTile => ({ id: `eg:${type}`, role: around, mark: <ConnectorLogo connectorType={type} size={64} /> }),
    ),
    { id: "sheet:document", role: around, sheet: "document" },
    ...READABLE.slice(3).map(
      (type): BrewTile => ({ id: `eg:${type}`, role: around, mark: <ConnectorLogo connectorType={type} size={64} /> }),
    ),
  ];
  const message: BrewTile = {
    id: "message",
    sheet: "email",
    role: stage === "paste" ? "hold" : "gone",
    inside: true,
  };
  return [...ais, ...examples, message];
}
