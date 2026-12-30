import { useState } from "react";

import { useI18n } from "@/lib/i18n";
import { AILogo } from "./AILogo";
import { Arrow } from "./Arrow";
import { copyText } from "./copyText";
import { AI_LINKS, type WelcomeAI } from "./model";
import { pasteKeys } from "./pasteKeys";

/** The hand-off to the person's own AI: the message itself, already copied,
 * and where to put it. It stays until they say it is sent or work arrives. */
export function PasteStep({
  ai,
  aiName,
  message,
  copied: copiedAlready,
  onSent,
  onChange,
}: {
  ai: WelcomeAI;
  aiName: string;
  message: string;
  copied: boolean;
  onSent: () => void;
  onChange: () => void;
}) {
  const { t: i18nT } = useI18n();
  const [copied, setCopied] = useState(copiedAlready);
  const [refused, setRefused] = useState(false);
  const keys = pasteKeys();
  const link = AI_LINKS[ai];

  async function copy() {
    const worked = await copyText(message);
    setCopied(worked);
    setRefused(!worked);
  }

  return (
    <>
      <h1>{i18nT("Paste this into {value0}", { value0: aiName })}</h1>
      <div className="lw-sheen lw-message">
        <div className="lw-composer">
          <p>{message}</p>
          <div>
            <b>{copied ? i18nT("Copied") : i18nT("Your message")}</b>
            <button type="button" className="lw-go" data-copied={copied} onClick={() => void copy()}>
              {copied ? i18nT("Copy again") : i18nT("Copy")}
              <svg className="lw-arrow" viewBox="0 0 24 24" aria-hidden>
                {copied ? <path d="M5 12.5l4.5 4.5L19 7.5" /> : <path d="M9 9h11v11H9zM5 15H4V4h11v1" />}
              </svg>
            </button>
          </div>
        </div>
      </div>
      {refused ? (
        <p className="lw-error" role="alert">
          {i18nT("Your browser did not allow copying. Select the message above and copy it.")}
        </p>
      ) : null}
      <ol className="lw-do">
        <li>
          {link
            ? i18nT("Open {value0}", { value0: aiName })
            : i18nT("Go to {value0} on your computer", { value0: aiName })}
        </li>
        <li>
          {keys
            ? i18nT("Paste the message with {value0}", { value0: keys })
            : i18nT("Paste the message")}
        </li>
        <li>{i18nT("Press send")}</li>
      </ol>
      {link ? (
        <a className="lw-go" href={link} target="_blank" rel="noreferrer" onClick={() => void copy()}>
          <AILogo ai={ai} />
          {i18nT("Open {value0}", { value0: aiName })}
          <Arrow />
        </a>
      ) : null}
      <div className={link ? "lw-pair" : "lw-list"}>
        <button type="button" className={link ? "lw-alt lw-sent" : "lw-go lw-sent"} onClick={onSent}>
          {i18nT("I sent it")}
        </button>
        <button type="button" className="lw-alt" onClick={onChange}>
          {i18nT("Change what I asked")}
        </button>
      </div>
    </>
  );
}
