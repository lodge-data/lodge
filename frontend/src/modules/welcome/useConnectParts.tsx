import type { ReactNode } from "react";

import { useI18n } from "@/lib/i18n";
import { mcpServerUrl } from "@/modules/setup/codingAgent";
import { AI_NAMES, isCodingAI, type WelcomeAI } from "./model";
import { Bones, Picture } from "./Picture";

export interface ConnectPart {
  title: string;
  lead: string;
  code?: string;
  /** Which accounts the AI's maker lets add Lodge, said before they start. */
  limit?: string;
  /** Opens the person's app instead of copying something. */
  href?: string;
  copyLabel?: string;
  next: string;
  picture: ReactNode;
}

const COMMANDS = {
  claude_code: (url: string) => `claude mcp add --transport http lodge ${url}`,
  codex: (url: string) => `codex mcp add lodge --url ${url}`,
};

/** Cursor's own link for adding a server; it opens Cursor and asks first. */
const cursorLink = (url: string) =>
  `cursor://anysphere.cursor-deeplink/mcp/install?name=lodge&config=${encodeURIComponent(btoa(JSON.stringify({ url })))}`;

/** What to do in the person's own AI, one instruction at a time. After the
 * last one the page waits for the sign-in to arrive. */
export function useConnectParts(ai: WelcomeAI | null): ConnectPart[] {
  const { t: i18nT } = useI18n();
  const url = mcpServerUrl();
  if (!ai || ai === "lodge") return [];
  if (ai === "cursor") {
    return [
      {
        title: i18nT("Add Lodge to Cursor"),
        lead: i18nT("This opens Cursor and asks if you want to add Lodge. Choose Install."),
        href: cursorLink(url),
        next: i18nT("Open Cursor"),
        picture: (
          <Picture ai={ai} title={i18nT("Install MCP server")}>
            <div className="lw-pad">
              <div>{i18nT("Name")}</div>
              <div className="lw-field">lodge</div>
              <div>{i18nT("Address")}</div>
              <div className="lw-field">{url}</div>
              <span className="lw-chip lw-hot">{i18nT("Install")}</span>
            </div>
          </Picture>
        ),
      },
    ];
  }
  if (isCodingAI(ai)) {
    const command = COMMANDS[ai](url);
    return [
      {
        title: i18nT("Paste this in your terminal"),
        lead: i18nT("It adds Lodge to {value0}.", { value0: AI_NAMES[ai] }),
        code: command,
        copyLabel: i18nT("Copy the command"),
        next: i18nT("I ran it"),
        picture: (
          <Picture ai={ai} title={i18nT("Terminal")}>
            <div className="lw-pad lw-code" style={{ margin: 0, border: 0, borderRadius: 0 }}>
              $ {command}
            </div>
          </Picture>
        ),
      },
    ];
  }
  const name = AI_NAMES[ai];
  const where = {
    claude: {
      page: i18nT("Connectors"),
      add: i18nT("Add custom connector"),
      title: i18nT("In Claude, open Settings, then Connectors"),
      after: i18nT("Name it Lodge. Leave everything else as it is, then choose Add."),
      limit: i18nT("On a Team or Enterprise plan, an owner of your Claude organization adds it first."),
    },
    chatgpt: {
      page: i18nT("Plugins"),
      add: i18nT("Add custom MCP server"),
      title: i18nT("In ChatGPT, open Plugins and select +"),
      after: i18nT("Name it Lodge and select OAuth. Then choose Create as a plugin and install it."),
      limit: i18nT(
        "OpenAI lists this for ChatGPT Business, Enterprise and Edu. On other plans you may not see it.",
      ),
    },
    gemini: {
      page: i18nT("Connected Apps"),
      add: i18nT("Custom apps"),
      title: i18nT("In Gemini, open Settings, then Connected Apps"),
      after: i18nT("Name it Lodge, then choose Next and follow the steps."),
      limit: i18nT(
        "Google allows this only on a personal account in the US, in English, with history turned on. Work and school accounts do not have it yet.",
      ),
    },
  }[ai];
  return [
    {
      title: where.title,
      lead: i18nT("Keep this page open next to it. The picture shows where to click."),
      limit: where.limit,
      next: i18nT("I'm there"),
      picture: (
        <Picture ai={ai} title={i18nT("{value0} settings", { value0: name })}>
          <div className="lw-settings">
            <div>
              <span>{i18nT("General")}</span>
              <span>{i18nT("Account")}</span>
              <span className="lw-hot">{where.page}</span>
            </div>
            <div className="lw-pad">
              <Bones />
            </div>
          </div>
        </Picture>
      ),
    },
    {
      title: i18nT("Choose {value0} and paste this", { value0: where.add }),
      lead: where.after,
      code: url,
      copyLabel: i18nT("Copy the address"),
      next: i18nT("I pasted it"),
      picture: (
        <Picture ai={ai} title={where.add}>
          <div className="lw-pad">
            <div>{i18nT("Name")}</div>
            <div className="lw-field">Lodge</div>
            <div>{i18nT("Address")}</div>
            <div className="lw-field lw-hot">{url}</div>
            <span className="lw-chip">{i18nT("Add")}</span>
          </div>
        </Picture>
      ),
    },
  ];
}
