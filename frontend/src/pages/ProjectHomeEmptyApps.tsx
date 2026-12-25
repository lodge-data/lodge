import { IconArrowUpRight } from "@tabler/icons-react";

import { EmptyState } from "@/components/ui/empty-state";
import { useI18n } from "@/lib/i18n";

const GUIDED_TUTORIAL_URL =
  "https://docs.lodgelabs.ai/getting-started/guided-walkthrough";

export function ProjectHomeEmptyApps() {
  const { t: i18nT } = useI18n();

  return (
    <EmptyState
      title={i18nT("No apps yet")}
      description={i18nT(
        "Follow the guided tutorial to download the sample data and build your first operational app, or describe your own app in chat.",
      )}
      action={
        <a
          href={GUIDED_TUTORIAL_URL}
          target="_blank"
          rel="noreferrer"
          className="inline-flex items-center gap-1.5 text-body font-medium text-primary hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          {i18nT("Follow the guided tutorial")}
          <IconArrowUpRight className="size-3.5" aria-hidden />
        </a>
      }
    />
  );
}
