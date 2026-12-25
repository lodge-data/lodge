import { useEditorSession } from "@/hooks/useEditorSession";
import { useState, type ReactNode } from "react";
import { extractErrorMessage } from "@/api/response";
import { ConfigurationWalkthrough } from "@/components/workbench/ConfigurationWalkthrough";
import { defineSourceText, useI18n } from "@/lib/i18n";
import {
  accessTestBody,
  formFromAccess,
  signInSettingsFromForm,
  testAccess,
  withDerived,
  type AccessMode,
  type AccessRead,
  type AccessTestResult,
  type AccessUpdate,
  type SignInForm,
} from "./publicAppAccess";
import { HandoffStep, ModeStep, ProviderStep, ReviewStep } from "./PublicAppAccessSteps";

/** A step the caller adds before or after the access steps. */
export interface ExtraStep {
  label: string;
  /** Renders the step for the access mode chosen so far. */
  render: (mode: AccessMode) => ReactNode;
  /** The problem that keeps the user on this step, as source text, or null. */
  problem?: () => string | null;
}

/**
 * The guided flow that sets who may use a hosted or external app: anyone with
 * its link or id, or the users the owner's identity provider signs in, and how
 * their tokens are verified. Opens prefilled with the current settings.
 */
export function PublicAppAccessWalkthrough({
  open,
  onOpenChange,
  title,
  kind,
  initial,
  testPath,
  leadingSteps = [],
  trailingSteps = [],
  review,
  submitLabel,
  submitIcon,
  onSubmit,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  /** A hosted app has a sign-in page and embeds; an external app is anonymous only on request. */
  kind: "hosted" | "external";
  initial: AccessRead | null;
  testPath: string;
  leadingSteps?: ExtraStep[];
  trailingSteps?: ExtraStep[];
  /** What else the final review says will happen (for example, publishing). */
  review?: ReactNode;
  submitLabel: string;
  submitIcon?: ReactNode;
  onSubmit: (access: AccessUpdate) => Promise<void>;
}) {
  const { t: i18nT } = useI18n();
  // External apps require sign-in and hosted apps are for the organization
  // unless the owner chooses otherwise. Anonymous access is always explicit.
  const defaultMode: AccessMode =
    initial?.mode ?? (kind === "external" ? "signed_in" : "organization");
  const [mode, setMode] = useState<AccessMode>(defaultMode);
  const [form, setForm] = useState<SignInForm>(() => formFromAccess(initial));
  const [acknowledged, setAcknowledged] = useState(false);
  const [step, setStep] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [test, setTest] = useState<AccessTestResult | null>(null);

  useEditorSession(open, JSON.stringify([kind, testPath]), () => {
    setMode(defaultMode);
    setForm(formFromAccess(initial));
    setAcknowledged(false);
    setStep(0);
    setError(null);
    setTest(null);
  });

  const set = <K extends keyof SignInForm>(key: K, value: SignInForm[K]) =>
    setForm((current) => ({ ...current, [key]: value }));

  const signedIn = mode === "signed_in";
  const steps: ExtraStep[] = [
    ...leadingSteps,
    {
      label: i18nT("Who can use it"),
      render: () => (
        <ModeStep
          kind={kind}
          mode={mode}
          onMode={setMode}
          acknowledged={acknowledged}
          onAcknowledged={setAcknowledged}
        />
      ),
      problem: () =>
        kind === "external" && mode === "link" && !acknowledged
          ? defineSourceText("Confirm that anyone with the app id may read this app's data.")
          : null,
    },
    ...(signedIn
      ? [
          {
            label: i18nT("How users sign in"),
            render: () => (
              <ProviderStep form={form} set={set} onTest={runTest} test={test} busy={busy} />
            ),
            problem: () => {
              const result = signInSettingsFromForm(form);
              return "problem" in result ? result.problem : null;
            },
          },
          {
            label: i18nT("What the app sees"),
            render: () => <HandoffStep form={form} set={set} kind={kind} />,
          },
        ]
      : []),
    ...trailingSteps,
    {
      label: i18nT("Review"),
      render: () => <ReviewStep kind={kind} mode={mode} form={form} extra={review} />,
    },
  ];
  const finalStep = steps.length - 1;
  const current = steps[Math.min(step, finalStep)];

  async function runTest(fill: boolean) {
    setBusy(true);
    setError(null);
    try {
      const result = await testAccess(testPath, accessTestBody(form));
      setTest(result);
      if (fill) setForm((existing) => withDerived(existing, result.derived));
    } catch (failure) {
      setError(extractErrorMessage(failure, i18nT("The settings could not be tested.")));
    } finally {
      setBusy(false);
    }
  }

  function accessUpdate(): AccessUpdate | string {
    if (mode === "guest_link" || mode === "organization") return { mode };
    if (!signedIn) {
      return kind === "external"
        ? { mode: "link", acknowledge_anonymous: acknowledged }
        : { mode: "link" };
    }
    const result = signInSettingsFromForm(form);
    return "problem" in result ? result.problem : { mode: "signed_in", sign_in: result.settings };
  }

  async function submit() {
    const update = accessUpdate();
    if (typeof update === "string") {
      setError(i18nT(update));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await onSubmit(update);
      onOpenChange(false);
    } catch (failure) {
      setError(extractErrorMessage(failure, i18nT("The access settings could not be saved.")));
    } finally {
      setBusy(false);
    }
  }

  return (
    <ConfigurationWalkthrough
      open={open}
      onOpenChange={onOpenChange}
      title={title}
      steps={steps.map((s) => s.label)}
      step={Math.min(step, finalStep)}
      error={error}
      busy={busy}
      onBack={() => {
        setError(null);
        setStep((value) => Math.max(0, value - 1));
      }}
      onContinue={() => {
        const problem = current.problem?.() ?? null;
        if (problem) {
          setError(i18nT(problem));
          return;
        }
        setError(null);
        setStep((value) => Math.min(finalStep, value + 1));
      }}
      onSubmit={() => void submit()}
      submitLabel={submitLabel}
      submitIcon={submitIcon}
    >
      {current.render(mode)}
    </ConfigurationWalkthrough>
  );
}
