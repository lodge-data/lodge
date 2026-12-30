import { useState } from "react";

import { useI18n } from "@/lib/i18n";
import { AILogo } from "./AILogo";
import { copyText } from "./copyText";
import { AI_NAMES, askOutsideLink, OUTSIDE_QUESTION } from "./model";

/** For someone building with the AI inside Lodge who does not know what to ask
 * for: the AI they already use knows their work, so it can suggest something. */
export function AskYourAI() {
  const { t: i18nT } = useI18n();
  const [asked, setAsked] = useState(false);
  const question = i18nT(OUTSIDE_QUESTION);
  return (
    <div className="lw-suggest">
      <p>
        {asked
          ? i18nT("Pick the idea you like and paste it in the box above.")
          : i18nT("Not sure? Ask an AI that knows your work what Lodge could do for you.")}
      </p>
      <div className="lw-pair">
        {(["chatgpt", "claude"] as const).map((ai) => (
          <a
            key={ai}
            className="lw-alt"
            href={askOutsideLink(ai, question)}
            target="_blank"
            rel="noreferrer"
            onClick={() => {
              setAsked(true);
              // In case that AI opens without the question in it.
              void copyText(question);
            }}
          >
            <AILogo ai={ai} />
            {i18nT("Ask {value0}", { value0: AI_NAMES[ai] })}
          </a>
        ))}
      </div>
    </div>
  );
}
