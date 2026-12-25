import { IconCheck, IconEye, IconPencil, IconRobot } from "@tabler/icons-react";

import { defineSourceText } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import type {
  ConnectionAccess,
  ConnectionPolicy,
} from "@/modules/admin/connectors/connectorSetup/types";
import type { ChangeCapability } from "./connectorCapabilities";

/**
 * Everything a connection can do, grouped the way people decide about it:
 * what Lodge reads (always), what it may change (each off until allowed),
 * and whether pipelines may run it with nobody watching.
 */
export function CapabilityPanel({
  provider,
  reads,
  changes,
  value,
  onChange,
  policy,
  grantedActions,
  reconnectAction,
}: {
  provider: string;
  reads: string[];
  changes: ChangeCapability[];
  value: ConnectionAccess;
  onChange?: (value: ConnectionAccess) => void;
  policy: ConnectionPolicy;
  /** On a connected account: actions its sign-in already authorized. */
  grantedActions?: string[];
  /** The one action Save can request through a new sign-in. */
  reconnectAction?: string;
}) {
  const editable = Boolean(onChange);
  const personal = value.audience === "personal";
  const backgroundDisabled = !editable || personal || !policy.allow_background;
  function backgroundHint() {
    if (!policy.allow_background)
      return defineSourceText("Your organization does not allow unattended use of shared connections.");
    if (personal && !policy.allow_sharing)
      return defineSourceText("Your organization does not allow sharing this login with other people's pipelines.");
    if (personal && editable)
      return defineSourceText("To enable this for other people's pipelines, choose Specific projects instead of Only me. Your own scheduled pipelines already use this login.");
    if (personal)
      return defineSourceText("Only the owner's scheduled pipelines can use this personal login.");
    return defineSourceText("Scheduled pipelines can sync and make allowed changes with nobody watching.");
  }
  return (
    <div className="divide-y rounded-lg border">
      <section className="p-3">
        <h3 className="flex items-center gap-2 text-sm font-semibold">
          <IconEye className="size-4 text-muted-foreground" />
          {defineSourceText("Reads from {value0}", { value0: provider })}
          <span className="ml-auto text-xs font-normal text-muted-foreground">
            {defineSourceText("Always on")}
          </span>
        </h3>
        {reads.length > 0 ? (
          <ul className="mt-2 grid gap-1 sm:grid-cols-2">
            {reads.map((item) => (
              <li key={item} className="flex items-start gap-1.5 text-sm">
                <IconCheck className="mt-0.5 size-3.5 shrink-0 text-emerald-600" />
                {item}
              </li>
            ))}
          </ul>
        ) : (
          <p className="mt-1 text-sm text-muted-foreground">
            {defineSourceText("Only what you choose to bring in.")}
          </p>
        )}
      </section>
      <section className="p-3">
        <h3 className="flex items-center gap-2 text-sm font-semibold">
          <IconPencil className="size-4 text-muted-foreground" />
          {defineSourceText("Changes in {value0}", { value0: provider })}
          <span className="ml-auto text-xs font-normal text-muted-foreground">
            {changes.length === 0
              ? defineSourceText("Read only")
              : defineSourceText("Off until you allow them")}
          </span>
        </h3>
        {changes.length === 0 ? (
          <p className="mt-1 text-sm text-muted-foreground">
            {defineSourceText("Lodge never changes anything in {value0}.", {
              value0: provider,
            })}
          </p>
        ) : (
          <ul className="mt-2 space-y-0.5">
            {changes.map((change) => {
              const allowed = value.allowed_actions.includes(change.action);
              const needsSignIn =
                grantedActions !== undefined &&
                !grantedActions.includes(change.action) &&
                change.action !== reconnectAction;
              const disabled = !editable || !policy.allow_writes || needsSignIn;
              return (
                <li key={change.action}>
                  <label
                    className={cn(
                      "-mx-2 flex items-center gap-2 rounded-lg px-2 py-1.5 text-body transition-colors duration-150",
                      disabled
                        ? "cursor-default opacity-75"
                        : "cursor-pointer hover:bg-surface-hover",
                    )}
                  >
                    <input
                      type="checkbox"
                      className="size-4 shrink-0"
                      checked={allowed}
                      disabled={disabled}
                      onChange={(event) =>
                        onChange?.({
                          ...value,
                          allowed_actions: event.target.checked
                            ? [...value.allowed_actions, change.action]
                            : value.allowed_actions.filter(
                                (item) => item !== change.action,
                              ),
                        })
                      }
                    />
                    <span className="min-w-0 flex-1">{change.label}</span>
                    {editable && needsSignIn && (
                      <span className="shrink-0 text-label text-muted-foreground">
                        {defineSourceText("Reconnect to allow")}
                      </span>
                    )}
                  </label>
                </li>
              );
            })}
          </ul>
        )}
        {changes.length > 0 && !policy.allow_writes && (
          <p className="mt-2 text-xs text-muted-foreground">
            {defineSourceText("Your organization doesn't allow changes through connections.")}
          </p>
        )}
      </section>
      <section className="p-3">
        <label
          className={cn(
            "-mx-2 flex items-start gap-2 rounded-lg px-2 py-1.5 text-body transition-colors duration-150",
            backgroundDisabled
              ? "cursor-default opacity-75"
              : "cursor-pointer hover:bg-surface-hover",
          )}
        >
          <input
            type="checkbox"
            className="mt-0.5 size-4"
            checked={value.background_enabled}
            disabled={backgroundDisabled}
            onChange={(event) =>
              onChange?.({ ...value, background_enabled: event.target.checked })
            }
          />
          <span className="min-w-0">
            <span className="flex items-center gap-2 font-semibold">
              <IconRobot className="size-4 text-muted-foreground" />
              {defineSourceText("Let pipelines use it unattended")}
            </span>
            <span className="block text-xs text-muted-foreground">
              {backgroundHint()}
            </span>
          </span>
        </label>
      </section>
    </div>
  );
}
