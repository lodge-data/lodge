import { useState } from "react";

import { useI18n } from "@/lib/i18n";
import { AILogo } from "./AILogo";
import { Arrow } from "./Arrow";
import { copyText } from "./copyText";
import type { WelcomeAI } from "./model";
import type { ConnectPart } from "./useConnectParts";

export function ConnectStep({
  ai,
  part,
  parts,
  aiName,
  onPart,
  onOther,
  onInside,
}: {
  ai: WelcomeAI;
  part: number;
  parts: ConnectPart[];
  aiName: string;
  onPart: (part: number) => void;
  /** Back to choosing which AI to connect. */
  onOther: () => void;
  /** Goes on with the AI inside Lodge, for someone who cannot connect theirs. */
  onInside: () => void;
}) {
  const { t: i18nT } = useI18n();
  const [copied, setCopied] = useState<number | null>(null);
  const [failed, setFailed] = useState(false);
  const current = parts[part];
  const inside = (
    <p className="lw-hint">
      {i18nT("Can't connect it?")}{" "}
      <button type="button" className="lw-link" onClick={onInside}>
        {i18nT("Use the AI inside Lodge")}
      </button>
    </p>
  );
  const back = (
    <div className={part > 0 ? "lw-pair" : "lw-list lw-back"}>
      {part > 0 ? (
        <button type="button" className="lw-alt" onClick={() => onPart(part - 1)}>
          {i18nT("Back")}
        </button>
      ) : null}
      <button type="button" className="lw-alt" onClick={onOther}>
        {i18nT("Use a different AI")}
      </button>
    </div>
  );

  if (!current) {
    return (
      <>
        <h1>{i18nT("Now choose Approve")}</h1>
        <p className="lw-lead">
          {ai === "claude_code"
            ? i18nT(
                "Type /mcp in Claude Code, pick Lodge and choose Authenticate. A Lodge page opens. Sign in, then choose Approve. This page moves on by itself.",
              )
            : ai === "cursor"
              ? i18nT(
                  "In Cursor's MCP settings, choose Connect next to Lodge. A Lodge page opens. Sign in, then choose Approve. This page moves on by itself.",
                )
              : i18nT(
                  "{value0} opens a Lodge page. Sign in, then choose Approve. This page moves on by itself.",
                  { value0: aiName },
                )}
        </p>
        <button type="button" className="lw-go" disabled>
          <AILogo ai={ai} />
          {i18nT("Waiting for {value0}", { value0: aiName })}
        </button>
        {ai === "codex" ? (
          <p className="lw-hint">
            {i18nT("If no page opened, run this:")} <code>codex mcp login lodge</code>
          </p>
        ) : null}
        <p className="lw-hint">
          {i18nT("Nothing opened?")}{" "}
          <button type="button" className="lw-link" onClick={() => onPart(0)}>
            {i18nT("Go through the steps again")}
          </button>
        </p>
        {inside}
        {back}
      </>
    );
  }

  const needsCopy = current.code !== undefined && copied !== part;
  return (
    <>
      <h1>{current.title}</h1>
      <p className="lw-lead">{current.lead}</p>
      {current.limit ? <p className="lw-note">{current.limit}</p> : null}
      {current.code ? <code className="lw-code">{current.code}</code> : null}
      {current.href ? (
        <a className="lw-go" href={current.href} onClick={() => onPart(part + 1)}>
          <AILogo ai={ai} />
          {current.next}
          <Arrow />
        </a>
      ) : (
      <button
        type="button"
        className="lw-go"
        onClick={async () => {
          if (needsCopy && current.code) {
            setFailed(!(await copyText(current.code)));
            setCopied(part);
            return;
          }
          onPart(part + 1);
        }}
      >
        {needsCopy ? current.copyLabel : current.next}
        <Arrow />
      </button>
      )}
      {failed && copied === part ? (
        <p className="lw-error" role="alert">
          {i18nT("Your browser did not allow copying. Select the text above and copy it.")}
        </p>
      ) : null}
      {inside}
      {back}
    </>
  );
}
