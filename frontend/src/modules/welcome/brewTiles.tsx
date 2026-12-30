import { ConnectorLogo } from "@/modules/admin/connectors/ConnectorLogo";
import type { AssetDescriptor } from "@/modules/workspace/api";
import { AILogo } from "./AILogo";
import type { BrewTile } from "./BrewView";
import { CHAT_AIS, CODING_AIS, type WelcomeAI } from "./model";

const AIS = [...CHAT_AIS, ...CODING_AIS];
/** What circles the pot while they say what they want: things Lodge can read. */
const READABLE = ["gmail", "google_drive", "slack", "postgres_readonly", "hubspot"];
const SOURCES_THROWN = 6;
const TABLE = /\.(csv|tsv|xlsx?|ods)$/i;

/** What is in the air at each step. */
export function brewTiles({
  stage,
  ai,
  sources,
  systems,
  onPick,
}: {
  stage: "pick" | "connect" | "ask" | "paste" | "build" | "done";
  ai: WelcomeAI | null;
  sources: AssetDescriptor[];
  systems: Record<string, string>;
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
    role: stage === "paste" ? "hold" : stage === "build" || stage === "done" ? "pour" : "gone",
    inside: true,
  };
  const arrived = [...sources]
    .reverse()
    .slice(-SOURCES_THROWN)
    .map((source): BrewTile => {
      return {
        id: source.id,
        role: "pour",
        label: source.name,
        ...(source.kind === "connector"
          ? { mark: <ConnectorLogo connectorType={systems[source.id] ?? ""} size={64} /> }
          : {
              sheet:
                source.kind === "datatable" ||
                source.kind === "spreadsheet_workspace" ||
                TABLE.test(source.name)
                  ? ("spreadsheet" as const)
                  : ("document" as const),
            }),
      };
    });
  return [...ais, ...examples, message, ...(stage === "build" || stage === "done" ? arrived : [])];
}
