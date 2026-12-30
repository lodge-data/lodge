import { useI18n } from "@/lib/i18n";
import { lodgeOrigin } from "@/modules/setup/codingAgent";
import { AILogo } from "./AILogo";
import { Arrow } from "./Arrow";
import { AI_NAMES, CODING_AIS, type WelcomeAI } from "./model";

const PUT_ONLINE =
  "https://github.com/lodge-data/lodge/blob/main/docs/operations/deploying.md#step-4-put-tls-in-front";

/** Shown in place of the connect steps when they could not work: the AI runs
 * on the internet and this Lodge does not. */
export function OutOfReach({
  aiName,
  onPick,
}: {
  aiName: string;
  onPick: (ai: WelcomeAI) => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <>
      <h1>{i18nT("{value0} can't reach this Lodge yet", { value0: aiName })}</h1>
      <p className="lw-lead">
        {i18nT(
          "It connects over the internet, and this Lodge runs at {value0}. Use an AI on this computer instead:",
          { value0: lodgeOrigin() },
        )}
      </p>
      <div className="lw-ais">
        {CODING_AIS.map((choice) => (
          <button key={choice} type="button" onClick={() => onPick(choice)}>
            <AILogo ai={choice} />
            {AI_NAMES[choice]}
            <Arrow />
          </button>
        ))}
        <button type="button" onClick={() => onPick("lodge")}>
          <AILogo ai="lodge" />
          {i18nT("AI inside Lodge")}
          <Arrow />
        </button>
      </div>
      <p className="lw-hint">
        {i18nT("To use {value0}, give Lodge an https address.", { value0: aiName })}{" "}
        <a className="lw-link" href={PUT_ONLINE} target="_blank" rel="noreferrer">
          {i18nT("See how")}
        </a>
      </p>
    </>
  );
}
