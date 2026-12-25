import { IconArrowRight } from "@tabler/icons-react";
import { Link } from "react-router-dom";

import { useI18n } from "@/lib/i18n";
import type { SetupStep } from "./api";
import { researchPathFor } from "./setupModel";
import { handedPrompt, type HandedPromptState } from "@/modules/research-agent/handedPrompt";

/** The data step: three plain ways to get data in, each one click away. */
export function DataStep({
  projectId,
  step,
}: {
  projectId: string;
  step: SetupStep;
}) {
  const { t: i18nT } = useI18n();
  const base = `/projects/${projectId}`;
  const dataPrompt = i18nT("Help me bring my data into this project.");
  const ways: { to: string; state?: HandedPromptState; action: string; text: string }[] = [
    {
      to: `${base}/workspace`,
      action: i18nT("Open the Library"),
      text: i18nT("Upload files: drop in PDFs, spreadsheets or documents."),
    },
    {
      to: `${base}/connections`,
      action: i18nT("Open connections"),
      text: i18nT(
        "Connect an app you already use, like Google Drive or Salesforce.",
      ),
    },
    {
      to: researchPathFor(projectId, dataPrompt),
      state: handedPrompt(dataPrompt),
      action: i18nT("Ask your AI"),
      text: i18nT("Tell your AI where your data lives and it brings it in."),
    },
  ];
  return (
    <div className="flex min-w-0 flex-col gap-2">
      <p className="break-words text-label text-muted-foreground">
        {step.status === "done"
          ? i18nT("Your data is in. Add more the same way any time.")
          : i18nT("Pick whichever way is easiest:")}
      </p>
      <ul className="m-0 flex list-none flex-col gap-2 p-0">
        {ways.map((way) => (
          <li
            key={way.to}
            className="flex min-w-0 flex-wrap items-center justify-between gap-x-3 gap-y-1 rounded-lg border border-border/70 bg-background px-3 py-2"
          >
            <span className="min-w-0 flex-1 break-words text-label">{way.text}</span>
            <Link
              to={way.to}
              state={way.state}
              className="inline-flex shrink-0 items-center gap-1 text-label font-medium text-foreground hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              {way.action}
              <IconArrowRight aria-hidden size={12} />
            </Link>
          </li>
        ))}
      </ul>
      <p className="break-words text-label text-muted-foreground">
        {i18nT(
          "Once your data is in, Lodge sorts it into your Data Map: the people, places and things it mentions, and how they connect.",
        )}
      </p>
    </div>
  );
}
