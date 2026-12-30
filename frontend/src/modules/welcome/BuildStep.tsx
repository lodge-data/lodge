import { Link } from "react-router-dom";

import { useI18n } from "@/lib/i18n";
import { startBuiltTour } from "@/modules/onboarding/tourStore";
import { DecisionInbox } from "@/modules/setup/DecisionInbox";
import type { ProjectSetupState } from "@/modules/setup/api";
import { AILogo } from "./AILogo";
import { Arrow } from "./Arrow";
import { BuildTasks } from "./BuildTasks";
import { AI_LINKS, hasData, type BuildResult, type WelcomeAI } from "./model";
import type { BuildMap } from "./useBuildMap";

export function BuildStep({
  projectId,
  ai,
  aiName,
  joining,
  setup,
  result,
  map,
  onChanged,
  onAgain,
  onShowMessage,
  onLeave,
  onOpenApp,
}: {
  projectId: string;
  ai: WelcomeAI;
  aiName: string;
  joining: boolean;
  setup: ProjectSetupState;
  result: BuildResult;
  map: BuildMap;
  onChanged: () => void;
  onAgain: () => void;
  onShowMessage: () => void;
  onLeave: () => void;
  onOpenApp: () => void;
}) {
  const { t: i18nT } = useI18n();
  const base = `/projects/${projectId}`;
  const seatsLeft =
    setup.seats_limit === null ? null : Math.max(0, setup.seats_limit - setup.seats_used);

  const showAround = () => {
    startBuiltTour({ aiName, aiLink: AI_LINKS[ai] ?? null, chatHere: ai === "lodge", appPath: null });
    onLeave();
  };

  if (result.app) {
    return (
      <>
        <h1>{i18nT("Your app is here")}</h1>
        <p className="lw-lead">
          {i18nT(
            "Next, see it inside Lodge, along with everything {value0} made for it.",
            { value0: aiName },
          )}
        </p>
        <button type="button" className="lw-go" onClick={onOpenApp}>
          {i18nT("Open it in Lodge")}
          <Arrow />
        </button>
        <div className="lw-pair">
          <button type="button" className="lw-alt" onClick={onAgain}>
            {i18nT("Build something else")}
          </button>
          <Link className="lw-alt" to={`${base}/members`} onClick={onLeave}>
            {i18nT("Add a teammate")}
          </Link>
        </div>
      </>
    );
  }
  if (result.version) {
    return (
      <>
        <h1>{i18nT("Your test version is started")}</h1>
        <p className="lw-lead">
          {i18nT(
            "It is called {value0}. The version everyone uses has not changed. {value1} gives you a link to open it when it is ready.",
            { value0: result.version.name, value1: aiName },
          )}
        </p>
        <Link className="lw-go" to={`${base}/branches`} onClick={onLeave}>
          {i18nT("See what changed")}
          <Arrow />
        </Link>
        <div className="lw-pair">
          <button type="button" className="lw-alt" onClick={onAgain}>
            {i18nT("Ask for something else")}
          </button>
          <Link className="lw-alt" to={`${base}/workspace`} onClick={showAround}>
            {i18nT("Look around")}
          </Link>
        </div>
      </>
    );
  }

  return (
    <>
      <h1>
        {setup.pending_input_requests > 0
          ? i18nT("{value0} needs an answer from you", { value0: aiName })
          : i18nT("{value0} takes it from here", { value0: aiName })}
      </h1>
      <p className="lw-lead">
        {setup.pending_input_requests > 0
          ? i18nT("Answer here and it keeps going.")
          : joining
          ? i18nT(
              "Keep talking to {value0} there. Anything it makes for you shows up on this page.",
              { value0: aiName },
            )
          : i18nT(
              "Answer its questions in {value0}. Each step ticks off here as it happens.",
              { value0: aiName },
            )}
      </p>
      {setup.pending_input_requests > 0 ? (
        <div className="lw-asks dark bg-card text-card-foreground">
          <DecisionInbox
            projectId={projectId}
            focusId={null}
            seatsLeft={seatsLeft}
            onChanged={onChanged}
          />
        </div>
      ) : null}
      {joining || setup.pending_input_requests > 0 ? null : (
        <BuildTasks map={map} dataIn={hasData(setup)} />
      )}
      {AI_LINKS[ai] ? (
        <a className="lw-go" href={AI_LINKS[ai]} target="_blank" rel="noreferrer">
          <AILogo ai={ai} />
          {i18nT("Open {value0}", { value0: aiName })}
          <Arrow />
        </a>
      ) : null}
      <div className="lw-pair">
        {setup.pending_input_requests > 0 ? (
          <button type="button" className="lw-alt" onClick={onAgain}>
            {i18nT("Ask for something else")}
          </button>
        ) : (
          <button type="button" className="lw-alt" onClick={onShowMessage}>
            {i18nT("Show my message again")}
          </button>
        )}
        <Link className="lw-alt" to={`${base}/workspace`} onClick={onLeave}>
          {i18nT("Look around Lodge")}
        </Link>
      </div>
    </>
  );
}
