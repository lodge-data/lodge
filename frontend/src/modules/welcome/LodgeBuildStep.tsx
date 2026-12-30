import { useState } from "react";
import { Link } from "react-router-dom";

import { MarkdownText } from "@/components/shared/MarkdownText";
import { useI18n } from "@/lib/i18n";
import { ConnectCard } from "@/modules/connections/ConnectCard";
import { DecisionInbox } from "@/modules/setup/DecisionInbox";
import { ApprovalPromptCard } from "@/modules/research-agent/ApprovalPromptCard";
import { Arrow } from "./Arrow";
import { BuildTasks } from "./BuildTasks";
import { DropFiles } from "./DropFiles";
import { FilePicker } from "./FilePicker";
import { connectionsAsked } from "./connectionsAsked";
import type { BuildMap } from "./useBuildMap";
import type { LodgeBuild } from "./useLodgeBuild";

/** The AI inside Lodge at work: what it is doing, and a place to answer it. */
export function LodgeBuildStep({
  projectId,
  build,
  map,
  dataIn,
  appName,
  questions,
  chat,
  seatsLeft,
  onChanged,
  onAgain,
  onLeave,
}: {
  projectId: string;
  build: LodgeBuild;
  map: BuildMap;
  dataIn: boolean;
  appName: string | null;
  /** Questions it put on a card and is waiting on. */
  questions: number;
  chat: string | null;
  seatsLeft: number | null;
  onChanged: () => void;
  onAgain: () => void;
  onLeave: () => void;
}) {
  const { t: i18nT } = useI18n();
  const [answer, setAnswer] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const [connected, setConnected] = useState<{ said: string; types: string[] }>({
    said: "",
    types: [],
  });
  const waiting = build.phase === "waiting";
  const asked = connectionsAsked(build.said);
  const toConnect = waiting && !build.failed ? asked.types : [];

  // Once everything it asked for is connected it carries on by itself.
  const onConnected = (type: string) => {
    const before = connected.said === build.said ? connected.types : [];
    const types = [...new Set([...before, type])];
    setConnected({ said: build.said, types });
    if (toConnect.every((item) => types.includes(item)))
      void build.reply(i18nT("It is connected now. Keep going."));
  };

  const addFiles = (files: File[]) => {
    if (!files.length) return;
    setProblem(null);
    build
      .replyWithFiles(i18nT("Here is the file. Keep going."), files)
      .catch((cause: unknown) =>
        setProblem(cause instanceof Error ? cause.message : i18nT("That file could not be added. Try again.")),
      );
  };

  const send = () => {
    const text = answer.trim();
    if (!text) return;
    setAnswer("");
    void build.reply(text);
  };

  const keepGoing = () => {
    setProblem(null);
    build
      .resume()
      .catch(() => setProblem(i18nT("Lodge could not be reached. It tries again by itself.")));
  };

  return (
    <>
      <h1>
        {build.reconnecting
          ? i18nT("Reconnecting to Lodge")
          : build.failed
          ? i18nT("It stopped before it finished")
          : build.approval
            ? i18nT("Lodge needs your OK")
            : questions > 0
              ? i18nT("Lodge needs you for a second")
            : toConnect.length
              ? i18nT("Connect your data")
            : waiting
              ? i18nT("Your turn")
              : i18nT("Lodge is building it")}
      </h1>
      {(toConnect.length ? asked.rest : build.said) && !build.failed && questions === 0 ? (
        <div className="lw-said" data-now={waiting ? undefined : ""}>
          <MarkdownText
            components={{ a: ({ children }) => <>{children}</>, h1: "h4", h2: "h4", h3: "h4" }}
          >
            {toConnect.length ? asked.rest : build.said}
          </MarkdownText>
        </div>
      ) : null}
      {build.reconnecting ? (
        <p className="lw-lead">
          {i18nT("Your build keeps going in the meantime. This page picks it up as soon as it can.")}
        </p>
      ) : build.failed ? (
        <>
          <p className="lw-lead">{build.failed}</p>
          <button
            type="button"
            className="lw-go"
            onClick={keepGoing}
          >
            {i18nT("Keep going")}
            <Arrow />
          </button>
        </>
      ) : null}
      {build.approval ? (
        <div className="lw-asks dark bg-card text-card-foreground">
          <ApprovalPromptCard {...build.approval} onDecide={build.decide} />
        </div>
      ) : null}
      {questions > 0 && !build.failed ? (
        <div className="lw-asks dark bg-card text-card-foreground">
          <DecisionInbox
            projectId={projectId}
            focusId={null}
            seatsLeft={seatsLeft}
            conversationId={chat ?? undefined}
            onChanged={() => {
              onChanged();
              // It stops waiting after a few minutes, so an answer after that picks it up again.
              if (waiting) void build.reply(i18nT("I answered your question. Keep going."));
            }}
          />
        </div>
      ) : null}
      {toConnect.length ? (
        <div className="lw-connect dark text-card-foreground">
          {toConnect.map((type) => (
            <ConnectCard
              key={type}
              projectId={projectId}
              connectorType={type}
              onConnected={() => onConnected(type)}
            />
          ))}
        </div>
      ) : null}
      {build.failed || build.phase === "reading" ? null : waiting || questions > 0 ? (
        <FilePicker instead={questions > 0 || toConnect.length > 0} onFiles={addFiles} />
      ) : (
        <DropFiles onFiles={addFiles} />
      )}
      {problem ? <p className="lw-lead">{problem}</p> : null}
      {waiting || questions > 0 ? null : <BuildTasks map={map} dataIn={dataIn} appName={appName} progress={build.app} />}
      {build.failed || build.phase === "reading" ? null : (
        <form
          className="lw-composer lw-reply"
          onSubmit={(event) => {
            event.preventDefault();
            send();
          }}
        >
          <textarea
            aria-label={i18nT("Your answer")}
            placeholder={waiting ? i18nT("Your answer") : i18nT("Add something while it works")}
            value={answer}
            rows={1}
            maxLength={4000}
            onChange={(event) => setAnswer(event.target.value)}
            onKeyDown={(event) => {
              if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing) return;
              event.preventDefault();
              send();
            }}
          />
          <button type="submit" className="lw-go" disabled={!answer.trim()}>
            {i18nT("Send")}
            <Arrow />
          </button>
        </form>
      )}
      <div className="lw-pair">
        <button type="button" className="lw-alt" onClick={onAgain}>
          {i18nT("Ask for something else")}
        </button>
        <Link className="lw-alt" to={`/projects/${projectId}/workspace`} onClick={onLeave}>
          {i18nT("Look around Lodge")}
        </Link>
      </div>
    </>
  );
}
