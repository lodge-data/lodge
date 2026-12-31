import { useEffect, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { IconX } from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import { getWorkspaceOpenPath } from "@/hooks/workspaceRegistry";
import { useProjectEntitlements } from "@/hooks/useProjectEntitlements";
import { useI18n } from "@/lib/i18n";
import { useProjectSetup } from "@/modules/setup/useProjectSetup";
import { AILogo } from "./AILogo";
import { AppStage } from "./AppStage";
import { copyText } from "./copyText";
import {
  AI_LINKS,
  AI_NAMES,
  FIRST_PROGRESS,
  NEXT_QUESTION,
  saveProgress,
  type WelcomeAI,
  type WelcomeProgress,
} from "./model";
import { useNewWork } from "./useNewWork";

/** A pop-up in the corner while the person's own AI builds somewhere else:
 * whose turn it is, and the way into what it made. Closed while they wait, it
 * comes back when there is something to answer or open. */
export function OutsideBuildNotice({
  projectId,
  userId,
  ai,
  progress,
  onClose,
}: {
  projectId: string;
  userId: string;
  ai: WelcomeAI;
  progress: WelcomeProgress;
  onClose: () => void;
}) {
  const { t: i18nT } = useI18n();
  const entitlements = useProjectEntitlements(projectId);
  const { setup } = useProjectSetup(projectId, true);
  const { app, version } = useNewWork(
    projectId,
    progress.known,
    userId,
    entitlements.has("branch.read"),
    true,
  );
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    if (!copied) return;
    const timer = window.setTimeout(() => setCopied(false), 3_000);
    return () => window.clearTimeout(timer);
  }, [copied]);

  const aiName = AI_NAMES[ai];
  const waiting = (setup?.pending_input_requests ?? 0) > 0;
  const link = AI_LINKS[ai];
  const wait = !waiting && !app && !version;
  const [quiet, setQuiet] = useState(progress.quiet);
  const close = () => {
    if (!wait && !waiting) return finish();
    saveProgress(userId, projectId, { ...progress, quiet: true });
    setQuiet(true);
  };
  // An answer they still owe can be put away too, until the next one.
  useEffect(() => {
    if (waiting) setQuiet(false);
  }, [waiting]);
  const finish = () => {
    saveProgress(userId, projectId, FIRST_PROGRESS);
    onClose();
  };
  let text: string;
  let action: ReactNode;
  if (waiting) {
    text = i18nT("{value0} needs an answer from you", { value0: aiName });
    action = (
      <Button size="sm" asChild>
        <Link to={`/projects/${projectId}/setup`}>{i18nT("Answer")}</Link>
      </Button>
    );
  } else if (app) {
    text = i18nT("{value0} made {value1}. It may still be adding to it.", {
      value0: aiName,
      value1: app.name,
    });
    action = (
      <Button size="sm" asChild>
        <Link to={getWorkspaceOpenPath("app", projectId, app.id)} onClick={finish}>
          {i18nT("Open it")}
        </Link>
      </Button>
    );
  } else if (version) {
    text = i18nT("{value0} started a test version called {value1}", {
      value0: aiName,
      value1: version.name,
    });
    action = (
      <Button size="sm" asChild>
        <Link to={`/projects/${projectId}/branches`} onClick={finish}>
          {i18nT("See what changed")}
        </Link>
      </Button>
    );
  } else {
    text = i18nT("{value0} is building. Answer its questions over there, and this tells you when there is something to open.", {
      value0: aiName,
    });
    action = (
      <>
        <Button
          size="sm"
          variant="ghost"
          onClick={() => void copyText(i18nT(NEXT_QUESTION)).then(setCopied)}
        >
          {copied
            ? i18nT("Copied. Paste it into {value0}", { value0: aiName })
            : i18nT("Ask what else it could do")}
        </Button>
        {link ? (
          <Button size="sm" variant="outline" asChild>
            <a href={link} target="_blank" rel="noreferrer">
              {i18nT("Open {value0}", { value0: aiName })}
            </a>
          </Button>
        ) : null}
      </>
    );
  }

  return (
    <>
      {quiet && (wait || waiting) ? null : (
        <section
          key={text}
          aria-label={i18nT("What {value0} is doing", { value0: aiName })}
          data-testid="outside-build"
          className="fixed bottom-4 right-4 z-40 flex w-[min(22rem,calc(100vw-2rem))] flex-col gap-3 rounded-lg border border-border bg-popover p-4 text-popover-foreground shadow-lg motion-safe:animate-in motion-safe:fade-in motion-safe:slide-in-from-bottom-4"
        >
          <div className="flex items-start gap-2.5 text-meta">
            <span
              className="grid size-5 shrink-0 place-items-center [&_img]:size-5 dark:[&_[data-ai=chatgpt]]:invert dark:[&_[data-ai=cursor]]:invert"
              aria-hidden
            >
              <AILogo ai={ai} />
            </span>
            <p className="min-w-0 flex-1 break-words" role="status">
              {text}
            </p>
            <Button
              size="icon-sm"
              variant="ghost"
              className="-mr-1.5 -mt-1"
              aria-label={i18nT("Close")}
              onClick={close}
            >
              <IconX size={15} />
            </Button>
          </div>
          <div className="flex flex-wrap items-center justify-end gap-1.5">{action}</div>
        </section>
      )}
      {app ? <AppStage projectId={projectId} appId={app.id} /> : null}
    </>
  );
}
