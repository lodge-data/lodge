import { IconExternalLink } from "@tabler/icons-react";
import type { ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n";
import { ConnectorLogo } from "@/modules/admin/connectors/ConnectorLogo";
import { connectionAccountHref } from "@/modules/connections/connectionLinks";

import type { FieldActions } from "./FieldRow";
import type { AccountStep, ReviewSteps } from "./model";
import { useAllowTitle, useSourceNames, useTargetsText } from "./useReviewText";

function Step({
  number,
  icon,
  title,
  detail,
  action,
}: {
  number: number;
  icon: ReactNode;
  title: string;
  detail: string;
  action: ReactNode;
}) {
  return (
    <li className="flex flex-wrap items-center gap-x-3 gap-y-2 px-3 py-2.5">
      <span className="grid size-6 shrink-0 place-items-center rounded-full bg-primary text-xs font-semibold text-primary-foreground">
        {number}
      </span>
      <span className="shrink-0" aria-hidden>
        {icon}
      </span>
      <div className="min-w-40 flex-1">
        <p className="text-sm font-medium">{title}</p>
        <p className="text-xs text-muted-foreground">{detail}</p>
      </div>
      <div className="ml-auto shrink-0">{action}</div>
    </li>
  );
}

/**
 * Every fix, in the order that unblocks the most: logins first (one step per
 * login and permission, however many fields wait on it), then the fields
 * that need a person's choice.
 */
export function FixSteps({
  steps,
  actions,
}: {
  steps: ReviewSteps;
  actions: FieldActions;
}) {
  const { t: i18nT } = useI18n();
  const allowTitle = useAllowTitle();
  const sourceNames = useSourceNames();
  const targetsText = useTargetsText();
  let number = 0;
  const link = (step: AccountStep, allow: boolean) => (
    <Button asChild size="sm" variant={allow ? "default" : "outline"}>
      <a
        href={connectionAccountHref(
          actions.projectId,
          step.accountId,
          allow ? (step.action ?? undefined) : undefined,
        )}
        target="_blank"
        rel="noopener noreferrer"
      >
        {allow ? i18nT("Allow edits") : i18nT("Reconnect")}
        <IconExternalLink aria-hidden />
      </a>
    </Button>
  );
  return (
    <ol
      className="divide-y rounded-xl border"
      aria-label={i18nT("Steps to fix")}
    >
      {steps.allow.map((step) => {
        const kind = step.sources[0]?.kind ?? "";
        return (
          <Step
            key={`allow-${step.accountId}-${step.action}`}
            number={(number += 1)}
            icon={<ConnectorLogo connectorType={kind} size={20} />}
            title={allowTitle(step)}
            detail={i18nT(
              "{count, plural, one {# field waits on this} other {# fields wait on this}}: {value0}",
              { count: step.fieldKeys.size, value0: sourceNames(step) },
            )}
            action={link(step, true)}
          />
        );
      })}
      {steps.reconnect.map((step) => (
        <Step
          key={`reconnect-${step.accountId}`}
          number={(number += 1)}
          icon={
            <ConnectorLogo
              connectorType={step.sources[0]?.kind ?? ""}
              size={20}
            />
          }
          title={i18nT("Reconnect {value0}", { value0: sourceNames(step) })}
          detail={i18nT(
            "{count, plural, one {# field waits on this} other {# fields wait on this}}",
            { count: step.fieldKeys.size },
          )}
          action={link(step, false)}
        />
      ))}
      {steps.fields.map(({ source, field }) => (
        <Step
          key={`field-${source.key}-${field.key}`}
          number={(number += 1)}
          icon={<ConnectorLogo connectorType={source.kind} size={20} />}
          title={
            field.targets[0]
              ? i18nT("{value0} in {value1} › {value2}", {
                  value0: field.label,
                  value1: source.name,
                  value2: field.targets[0].place,
                })
              : i18nT("{value0} in {value1}", {
                  value0: field.label,
                  value1: source.name,
                })
          }
          detail={
            field.problems.find((p) => p.fix !== "allow_edits")?.reason ??
            targetsText(field.targets)
          }
          action={
            actions.canConfigure ? (
              <Button
                size="sm"
                variant="outline"
                onClick={() => actions.onFix(source, field)}
              >
                {field.problems.some((p) => p.fix === "pick_column")
                  ? i18nT("Pick column")
                  : i18nT("Review settings")}
              </Button>
            ) : (
              <span className="text-xs text-muted-foreground">
                {i18nT("A project administrator can fix this.")}
              </span>
            )
          }
        />
      ))}
    </ol>
  );
}
