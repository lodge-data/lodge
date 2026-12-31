import { useCallback, useEffect, useMemo, useState } from "react";
import { Navigate, useLocation, useNavigate, useParams } from "react-router-dom";

import { apiFetch } from "@/api/client";
import { FullScreenLoader } from "@/components/layout/FullScreenLoader";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { useActiveProject } from "@/hooks/useActiveProject";
import { useIsSystemAdmin } from "@/hooks/useIsSystemAdmin";
import { useProjectEntitlements } from "@/hooks/useProjectEntitlements";
import { useI18n } from "@/lib/i18n";
import { ConnectAIWalkthrough } from "@/modules/admin/ai/ConnectAIWalkthrough";
import { PlatformAISetup } from "@/modules/admin/ai/PlatformAISetup";
import { useWorkspaceAI } from "@/modules/admin/ai/useWorkspaceAI";
import type { ResearchCapabilities } from "@/modules/research-agent/ResearchViewModel";
import { mcpServerUrl } from "@/modules/setup/codingAgent";
import { fetchSetupState, saveSetupAgent, saveSetupGoal } from "@/modules/setup/api";
import { claimSetupAutoOpen } from "@/modules/setup/setupModel";
import { useProjectSetup } from "@/modules/setup/useProjectSetup";
import { AILogo } from "@/modules/welcome/AILogo";
import { AskYourAI } from "@/modules/welcome/AskYourAI";
import { AppStage } from "@/modules/welcome/AppStage";
import { Arrow } from "@/modules/welcome/Arrow";
import { BrewView } from "@/modules/welcome/BrewView";
import { BuildStep } from "@/modules/welcome/BuildStep";
import { ConnectStep } from "@/modules/welcome/ConnectStep";
import { copyText } from "@/modules/welcome/copyText";
import {
  AI_LINKS,
  AI_NAMES,
  buildRequest,
  hasData,
  CHAT_AIS,
  CODING_AIS,
  firstMessage,
  isChatAI,
  isCodingAI,
  isJoining,
  JOINED_CHANGE_IDEA,
  JOINED_IDEAS,
  NEW_PROJECT_IDEAS,
  SUGGEST_IDEA,
  SUGGEST_REQUEST,
  readProgress,
  saveProgress,
  STEP_LABELS,
  tasksDone,
  type WelcomeAI,
  type WelcomeProgress,
} from "@/modules/welcome/model";
import { OutOfReach } from "@/modules/welcome/OutOfReach";
import { PasteStep } from "@/modules/welcome/PasteStep";
import { DropFiles } from "@/modules/welcome/DropFiles";
import { FilePicker } from "@/modules/welcome/FilePicker";
import { LodgeBuildStep } from "@/modules/welcome/LodgeBuildStep";
import { webAICanReach } from "@/modules/welcome/reach";
import { sampleOrders } from "@/modules/welcome/sampleOrders";
import { useChatQuestions } from "@/modules/welcome/useChatQuestions";
import { useLodgeBuild } from "@/modules/welcome/useLodgeBuild";
import { useStepHistory } from "@/modules/welcome/useStepHistory";
import { Picture } from "@/modules/welcome/Picture";
import { brewTiles } from "@/modules/welcome/brewTiles";
import { useBuildMap } from "@/modules/welcome/useBuildMap";
import { useConnectParts } from "@/modules/welcome/useConnectParts";
import { listWork, useNewWork } from "@/modules/welcome/useNewWork";
import { getWorkspaceOpenPath } from "@/hooks/workspaceRegistry";
import { claimWelcome, startBuiltTour } from "@/modules/onboarding/tourStore";
import { useAuth } from "@/providers/AuthProvider";
import "@/modules/welcome/welcome.css";

const CONNECT_POLL_MS = 3_000;
const NOTHING_YET = { app: null, version: null };

/** The first thing a person sees in a project: connect your AI, say what you
 * want, watch it get built. Full screen, one action at a time, and it resumes
 * where they left off. */
export function WelcomePage() {
  const { projectId = "" } = useParams<{ projectId: string }>();
  const { user } = useAuth();
  if (!projectId || !user?.user_id) return <Navigate to="/" replace />;
  return (
    <Welcome key={`${user.user_id}:${projectId}`} projectId={projectId} userId={user.user_id} />
  );
}

function Welcome({ projectId, userId }: { projectId: string; userId: string }) {
  const { t: i18nT } = useI18n();
  const navigate = useNavigate();
  const location = useLocation();
  const { projects } = useActiveProject();
  const project = projects.find((item) => item.id === projectId);
  const projectName = project?.name ?? i18nT("your project");
  const { setup, error, apply, refresh } = useProjectSetup(projectId);
  const entitlements = useProjectEntitlements(projectId);
  const canReadBranches = entitlements.has("branch.read");
  const canChangeApps = entitlements.has("branch.write");
  const canSaveGoal = entitlements.has("agent.engagement.manage");
  const workspaceAI = useWorkspaceAI();
  const [connectingAI, setConnectingAI] = useState(false);
  // Whoever runs this installation connects the model everyone here uses.
  const runsLodge = useIsSystemAdmin();
  const [connectingModel, setConnectingModel] = useState(false);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [progress, setProgress] = useState(() => readProgress(userId, projectId));
  const { step, ai, part, want } = progress;
  const [copied, setCopied] = useState(false);
  const [files, setFiles] = useState<File[]>([]);
  const [focus, setFocus] = useState<string | null>(null);

  useEffect(() => claimWelcome(userId), [userId]);
  // Leaving here must not bounce back from the project's home page.
  useEffect(() => void claimSetupAutoOpen(projectId), [projectId]);

  const change = useCallback(
    (part: Partial<WelcomeProgress>) => {
      setProblem(null);
      setProgress((current) => {
        const next = { ...current, ...part };
        saveProgress(userId, projectId, next);
        return next;
      });
    },
    [projectId, userId],
  );
  const recordStep = useStepHistory(step, (earlier) => change({ step: earlier, part: 0 }));
  const go = useCallback(
    (part: Partial<WelcomeProgress>) => {
      change(part);
      if (part.step) recordStep(part.step);
    },
    [change, recordStep],
  );

  const aiName =
    ai === null ? "" : AI_NAMES[ai];
  const parts = useConnectParts(ai);
  const outOfReach = isChatAI(ai) && !webAICanReach(mcpServerUrl());
  const joining = setup !== null && isJoining(setup);
  const connected =
    setup?.agent_connections.some(
      (kind) => kind === "chat_assistant" || (isCodingAI(ai) && kind === "coding_agent"),
    ) ?? false;

  // The sign-in arrives on the server while the person is in another tab, so
  // this keeps checking in the background too.
  const connecting = step === "connect";
  useEffect(() => {
    if (!connecting) return;
    if (connected) {
      // Replaces the connect step in the browser's history: going back to it
      // would only move on again.
      change({ step: "ask", part: 0 });
      recordStep("ask", true);
      return;
    }
    const controller = new AbortController();
    const timer = window.setInterval(() => {
      fetchSetupState(projectId, controller.signal)
        .then((next) => !controller.signal.aborted && apply(next))
        .catch(() => undefined);
    }, CONNECT_POLL_MS);
    return () => {
      controller.abort();
      window.clearInterval(timer);
    };
  }, [apply, change, connected, connecting, projectId, recordStep]);

  const building = step === "build";
  useEffect(() => {
    if (!building) return;
    const timer = window.setInterval(() => !document.hidden && refresh(), 3_000);
    return () => window.clearInterval(timer);
  }, [building, refresh]);
  const result = useNewWork(projectId, progress.known, userId, canReadBranches, building);
  const inside = ai === "lodge";
  const lodge = useLodgeBuild(projectId, progress.chat, building && inside);
  const questions = useChatQuestions(projectId, progress.chat, building && inside);
  // Lodge saves the app before it is done with it, so its own turn has to end too.
  const finished =
    building &&
    (result.app !== null || result.version !== null) &&
    (!inside || (lodge.phase === "waiting" && lodge.failed === null));
  // Work arriving means the message got there, whether or not they said so.
  const started =
    inside ||
    progress.sent ||
    (setup !== null &&
      (setup.pending_input_requests > 0 || tasksDone(setup) > progress.doneBefore));
  const pasting = building && !finished && !started;
  const map = useBuildMap(projectId, building && !pasting);

  const ideas = useMemo(
    () =>
      !joining
        ? NEW_PROJECT_IDEAS
        : canChangeApps
          ? [...JOINED_IDEAS, JOINED_CHANGE_IDEA]
          : JOINED_IDEAS,
    [canChangeApps, joining],
  );
  // What they typed on the signup page, or the goal already saved here.
  const suggested = joining ? null : (setup?.goal ?? setup?.signup_goal ?? null);
  const asked = want || suggested || "";
  const message = useMemo(
    () => firstMessage(asked || i18nT(ideas[0]), { id: projectId, name: projectName }),
    [asked, i18nT, ideas, projectId, projectName],
  );

  function leave() {
    const from = (location.state as { from?: unknown } | null)?.from;
    navigate(typeof from === "string" ? from : `/projects/${projectId}/workspace`, {
      replace: true,
    });
  }

  async function pick(choice: WelcomeAI) {
    setFocus(null);
    if (choice === "lodge" && workspaceAI.needsConnection) {
      setConnectingAI(true);
      return;
    }
    if (choice === "lodge" && !(await insideAIReady())) {
      if (runsLodge) setConnectingModel(true);
      else {
        setProblem(
          i18nT(
            "The AI inside Lodge is not set up here yet. Ask the person who runs this Lodge to connect a model, or use your own AI.",
          ),
        );
      }
      return;
    }
    const skip = choice === "lodge" || connected;
    go({ ai: choice, step: skip ? "ask" : "connect", part: 0 });
  }

  /** Asked before they write their request, not after it fails. */
  async function insideAIReady(): Promise<boolean> {
    try {
      const now = await apiFetch<ResearchCapabilities>("/research/capabilities");
      return now.agent_configured;
    } catch {
      return true;
    }
  }

  // The same name again replaces the earlier copy.
  const addFiles = (added: File[]) =>
    setFiles((current) => [
      ...current.filter((item) => !added.some((file) => file.name === item.name)),
      ...added,
    ]);

  async function send() {
    const goal = asked.trim();
    if (!goal || !ai || busy) return;
    setBusy(true);
    setProblem(null);
    // Copy first: browsers only allow it right after the click.
    if (ai !== "lodge") setCopied(await copyText(message));
    let latest = setup;
    try {
      if (canSaveGoal && !joining && goal !== setup?.goal && goal !== i18nT(SUGGEST_REQUEST)) {
        apply(await saveSetupGoal(projectId, goal));
        latest = await saveSetupAgent(
          projectId,
          ai === "lodge" ? "built_in" : "chat_assistant",
        );
        apply(latest);
      }
      const { apps, branches } = await listWork(projectId, canReadBranches);
      const chat = ai === "lodge" ? await lodge.start(buildRequest(goal), files) : null;
      setFiles([]);
      go({
        want: goal,
        step: "build",
        known: [...apps, ...branches].map((item) => item.id),
        sent: false,
        doneBefore: latest ? tasksDone(latest) : 0,
        chat,
      });
    } catch (cause) {
      setProblem(cause instanceof Error ? cause.message : i18nT("Could not save that. Try again."));
    } finally {
      setBusy(false);
    }
  }

  if (!setup) {
    if (!error) return <FullScreenLoader />;
    return (
      <div className="lw">
        <section className="lw-panel">
          <div className="lw-col">
            <h1>{i18nT("This page could not load")}</h1>
            <p className="lw-lead">{error}</p>
            <button type="button" className="lw-go" onClick={refresh}>
              {i18nT("Try again")}
            </button>
            <button type="button" className="lw-link" onClick={leave}>
              {i18nT("Go to Lodge")}
            </button>
          </div>
        </section>
      </div>
    );
  }

  // A build goes on without this page, so going back a step must not lose it.
  const canReturn = !building && (progress.chat !== null || progress.sent);
  const returnToBuild = () =>
    go({ step: "build", ...(progress.chat ? { ai: "lodge" as const } : {}) });
  const stepIndex = finished ? 3 : { pick: 0, connect: 0, ask: 1, build: pasting ? 1 : 2 }[step];

  const picture =
    step === "connect" && !outOfReach
      ? (parts[part]?.picture ?? (
          <Picture title={i18nT("Lodge")} light>
            <div className="lw-pad">
              <p>{i18nT("It can do what you can do, and nothing more.")}</p>
              <span className="lw-chip lw-hot">{i18nT("Approve")}</span>
            </div>
          </Picture>
        ))
      : null;
  const tiles = brewTiles({
    stage: finished ? "done" : pasting ? "paste" : step,
    ai,
    sources: map.data,
    systems: map.systems,
    onPick: (choice) => void pick(choice),
  });
  // Once the work is done, the next visit starts fresh. Not a step in the
  // browser's history: the page they go to comes next there.
  const startOver = () =>
    change({ step: "pick", part: 0, want: "", known: [], chat: null, sent: false });
  // Lodge opens with a short tour of what their AI made.
  const openApp = () => {
    if (!result.app || !ai) return;
    const appPath = getWorkspaceOpenPath("app", projectId, result.app.id);
    startBuiltTour({ aiName, aiLink: AI_LINKS[ai] ?? null, chatHere: ai === "lodge", appPath });
    startOver();
    navigate(appPath);
  };
  const hover = (choice: WelcomeAI) => ({
    onPointerEnter: () => setFocus(`ai:${choice}`),
    onPointerLeave: () => setFocus(null),
    onFocus: () => setFocus(`ai:${choice}`),
    onBlur: () => setFocus(null),
  });

  return (
    <div className="lw" data-stage={building && !pasting ? "build" : "talk"}>
      <section className="lw-panel">
        <div className="lw-top">
          <img src="/branding/lodge-horizontal-white.svg" alt="Lodge" />
          {finished ? null : (
            <button type="button" className="lw-link" onClick={leave}>
              {i18nT("Finish later")}
            </button>
          )}
        </div>
        <div className="lw-col">
          <ol className="lw-steps" aria-label={i18nT("Steps")}>
            {STEP_LABELS.map((label, index) => {
              const forward = index === 2 && canReturn;
              const state =
                index < stepIndex || finished || forward ? "done" : index === stepIndex ? "now" : "next";
              const back = index < 2 && (index < stepIndex || (index === 0 && step === "connect"));
              return (
                <li key={index}>
                  <button
                    type="button"
                    data-state={state}
                    disabled={!back && !forward}
                    aria-current={index === stepIndex ? "step" : undefined}
                    onClick={() =>
                      forward ? returnToBuild() : go({ step: index === 0 ? "pick" : "ask", part: 0 })
                    }
                  >
                    {i18nT(label)}
                  </button>
                </li>
              );
            })}
          </ol>
          <div className="lw-body" key={`${step}:${part}:${finished}:${pasting}`} aria-live="polite">
            {step === "pick" ? (
              <>
                <h1>
                  {joining
                    ? i18nT("Welcome to {value0}", { value0: projectName })
                    : i18nT("Start by connecting your AI")}
                </h1>
                <p className="lw-lead">
                  {joining
                    ? i18nT(
                        "You use it through your own AI. Ask what is here, or tell it what you want.",
                      )
                    : i18nT(
                        "Tell it what you want. It builds your apps, connects your systems and walks you through every step. Lodge handles the data, the permissions and the hard parts.",
                      )}
                </p>
                {joining && !entitlements.loading ? (
                  <div className="lw-note">
                    <b>{i18nT("Not sure what you can touch?")}</b>
                    {canChangeApps
                      ? i18nT(
                          "Ask for a test version. Your AI makes the change there, and the version everyone uses stays the same.",
                        )
                      : i18nT(
                          "You can look around and ask anything. Your role cannot change the apps, so there is nothing to break.",
                        )}
                  </div>
                ) : null}
                <div className="lw-ais">
                  {[...CHAT_AIS, ...CODING_AIS].map((choice) => (
                    <button key={choice} type="button" onClick={() => void pick(choice)} {...hover(choice)}>
                      <AILogo ai={choice} />
                      {AI_NAMES[choice]}
                      <Arrow />
                    </button>
                  ))}
                  <button type="button" data-wide onClick={() => void pick("lodge")}>
                    <AILogo ai="lodge" />
                    {i18nT("I don't have one. Use the AI inside Lodge")}
                    <Arrow />
                  </button>
                </div>
              </>
            ) : null}
            {step === "connect" && outOfReach ? (
              <OutOfReach aiName={aiName} onPick={(choice) => void pick(choice)} />
            ) : null}
            {step === "connect" && ai && !outOfReach ? (
              <ConnectStep
                ai={ai}
                part={part}
                parts={parts}
                aiName={aiName}
                onPart={(next) => go({ part: next })}
                onOther={() => go({ step: "pick", part: 0 })}
                onInside={() => void pick("lodge")}
              />
            ) : null}
            {step === "ask" ? (
              <>
                <h1>{i18nT("What do you want to get done?")}</h1>
                <p className="lw-lead">
                  {i18nT("Say it like you'd say it to a person. Your AI asks about the rest.")}
                </p>
                <div className="lw-sheen">
                  <div className="lw-composer">
                    <textarea
                      aria-label={i18nT("What do you want to get done?")}
                      placeholder={i18nT(ideas[0])}
                      value={want || (suggested ?? "")}
                      maxLength={20_000}
                      onChange={(event) => go({ want: event.target.value })}
                    />
                    <button
                      type="button"
                      className="lw-go"
                      disabled={busy || !asked.trim()}
                      onClick={() => void send()}
                    >
                      {!inside ? i18nT("Next") : busy ? i18nT("Starting") : i18nT("Start")}
                      <Arrow />
                    </button>
                  </div>
                </div>
                {inside ? (
                  <div className="lw-files">
                    {files.length ? <DropFiles onFiles={addFiles} /> : null}
                    {files.map((file) => (
                      <button
                        key={file.name}
                        type="button"
                        onClick={() => setFiles((current) => current.filter((item) => item !== file))}
                      >
                        {file.name}
                        <span>{i18nT("Remove")}</span>
                      </button>
                    ))}
                    {files.length ? null : (
                      <>
                        <FilePicker onFiles={addFiles} />
                        {joining ? null : (
                          <button
                            type="button"
                            onClick={() => {
                              setFiles([sampleOrders()]);
                              if (!asked.trim()) go({ want: i18nT(ideas[0]) });
                            }}
                          >
                            {i18nT("Use sample orders")}
                          </button>
                        )}
                      </>
                    )}
                  </div>
                ) : null}
                <div className="lw-ideas">
                  {ideas.map((idea, index) => (
                    <button
                      key={index}
                      type="button"
                      aria-pressed={want === i18nT(idea)}
                      onClick={() => go({ want: i18nT(idea) })}
                    >
                      {i18nT(idea)}
                    </button>
                  ))}
                  {inside || joining ? null : (
                    <button
                      type="button"
                      aria-pressed={want === i18nT(SUGGEST_REQUEST)}
                      onClick={() => go({ want: i18nT(SUGGEST_REQUEST) })}
                    >
                      {i18nT(SUGGEST_IDEA)}
                    </button>
                  )}
                </div>
                {inside && !joining ? <AskYourAI /> : null}
              </>
            ) : null}
            {pasting && ai ? (
              <PasteStep
                ai={ai}
                aiName={aiName}
                message={message}
                copied={copied}
                onSent={() => go({ sent: true })}
                onChange={() => go({ step: "ask" })}
              />
            ) : null}
            {building && inside && !finished ? (
              <LodgeBuildStep
                projectId={projectId}
                build={lodge}
                map={map}
                dataIn={hasData(setup)}
                appName={result.app?.name ?? null}
                questions={questions.count}
                chat={progress.chat}
                seatsLeft={
                  setup.seats_limit === null
                    ? null
                    : Math.max(0, setup.seats_limit - setup.seats_used)
                }
                onChanged={() => {
                  refresh();
                  questions.reload();
                }}
                onAgain={() => go({ step: "ask", want: "" })}
              />
            ) : null}
            {building && !pasting && ai && (!inside || finished) ? (
              <BuildStep
                projectId={projectId}
                ai={ai}
                aiName={aiName}
                joining={joining}
                setup={setup}
                result={result}
                map={map}
                onChanged={refresh}
                onAgain={() => go({ step: "ask", want: "" })}
                onShowMessage={() => {
                  setCopied(false);
                  go({ sent: false, doneBefore: tasksDone(setup) });
                }}
                onLeave={() => finished && startOver()}
                onOpenApp={openApp}
              />
            ) : null}
            {canReturn ? (
              <button type="button" className="lw-link" onClick={returnToBuild}>
                {i18nT("Go back to your build")}
              </button>
            ) : null}
            {problem ? (
              <p className="lw-error" role="alert">
                {problem}
              </p>
            ) : null}
          </div>
        </div>
      </section>
      <aside className="lw-art">
        <BrewView
          tiles={tiles}
          map={map}
          result={finished ? result : NOTHING_YET}
          working={building && !pasting && !finished && (inside ? lodge.phase !== "waiting" && questions.count === 0 : setup.pending_input_requests === 0)}
          focus={focus}
          onFocus={setFocus}
          above={picture ? <div key={part}>{picture}</div> : null}
          caption={
            pasting
              ? i18nT("Once {value0} has your message, you watch it build here.", { value0: aiName })
              : null
          }
          poke={want}
          onOpenApp={result.app ? openApp : null}
        />
      </aside>
      {building && result.app ? <AppStage projectId={projectId} appId={result.app.id} /> : null}
      {connectingAI && workspaceAI.status ? (
        <ConnectAIWalkthrough
          status={workspaceAI.status}
          onClose={() => setConnectingAI(false)}
          onSaved={workspaceAI.setStatus}
        />
      ) : null}
      <Dialog open={connectingModel} onOpenChange={setConnectingModel}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{i18nT("Connect a model")}</DialogTitle>
            <DialogDescription>
              {i18nT(
                "The AI inside Lodge runs on a model you choose, with your own API key. You can change it later in Admin.",
              )}
            </DialogDescription>
          </DialogHeader>
          <PlatformAISetup
            onConnected={() => {
              setConnectingModel(false);
              go({ ai: "lodge", step: "ask", part: 0 });
            }}
          />
        </DialogContent>
      </Dialog>
    </div>
  );
}
