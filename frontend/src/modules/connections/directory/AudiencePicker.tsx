import { IconBuilding, IconFolder, IconLock, IconX } from "@tabler/icons-react";
import type { ComponentType } from "react";

import { defineSourceText } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import type {
  ConnectionAccess,
  ConnectionPolicy,
} from "@/modules/admin/connectors/connectorSetup/types";

interface AudienceOption {
  value: ConnectionAccess["audience"];
  Icon: ComponentType<{ className?: string }>;
  label: string;
  detail: string;
  tile: string;
  unavailable: string | null;
}

/**
 * Who can use a connection, laid out like sharing a file in the Library:
 * the owner, one "General access" choice that explains itself, and the list
 * of projects that have access. Same control when connecting and later.
 */
export function AudiencePicker({
  value,
  onChange,
  projects,
  projectId,
  canShareTenant,
  policy,
  ownerName,
  disabled = false,
}: {
  value: ConnectionAccess;
  onChange: (value: ConnectionAccess) => void;
  projects: { id: string; name: string }[];
  projectId: string;
  canShareTenant: boolean;
  policy: ConnectionPolicy;
  /** Whose login it is. Omit while connecting: then it is "you". */
  ownerName?: string | null;
  disabled?: boolean;
}) {
  const options: AudienceOption[] = [
    {
      value: "personal",
      Icon: IconLock,
      label: defineSourceText("Only {value0}", {
        value0: ownerName ?? defineSourceText("me"),
      }),
      detail: ownerName
        ? defineSourceText("Nobody else can use {value0}'s login, in any project.", {
            value0: ownerName,
          })
        : defineSourceText(
            "Nobody else can use your login, in any project. Teammates connect their own.",
          ),
      tile: "bg-amber-500/15 text-amber-700 dark:text-amber-300",
      unavailable: policy.allow_personal
        ? null
        : defineSourceText("Your organization requires shared connections."),
    },
    {
      value: "projects",
      Icon: IconFolder,
      label: defineSourceText("Specific projects"),
      detail: defineSourceText(
        "Members of the projects listed below can use it. The login itself stays private.",
      ),
      tile: "bg-sky-500/15 text-sky-700 dark:text-sky-300",
      unavailable: policy.allow_sharing
        ? null
        : defineSourceText("Your organization doesn't allow sharing connections."),
    },
    {
      value: "tenant",
      Icon: IconBuilding,
      label: defineSourceText("Everyone in the organization"),
      detail: defineSourceText(
        "Anyone in your organization can use it in any project. Best for team accounts.",
      ),
      tile: "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300",
      unavailable: !policy.allow_sharing
        ? defineSourceText("Your organization doesn't allow sharing connections.")
        : canShareTenant
          ? null
          : defineSourceText("Only organization admins can share with everyone."),
    },
  ];
  const shared = projects.filter((project) => value.project_ids.includes(project.id));
  const addable = projects.filter((project) => !value.project_ids.includes(project.id));

  const choose = (audience: ConnectionAccess["audience"]) =>
    onChange({
      ...value,
      audience,
      background_enabled: audience === "personal" ? false : value.background_enabled,
      project_ids:
        audience === "projects"
          ? value.project_ids.length
            ? value.project_ids
            : [projectId]
          : [],
    });

  return (
    <div className="space-y-3">
      <p className="text-xs text-muted-foreground">
        {ownerName
          ? defineSourceText("Lodge owner: {value0}", { value0: ownerName })
          : defineSourceText("Lodge owner: you")}
      </p>

      <div
        role="radiogroup"
        aria-label={defineSourceText("Who can use this connection")}
        className="space-y-2"
      >
        {options.map((option) => {
          const selected = option.value === value.audience;
          const lockedOut = option.unavailable !== null && !selected;
          const isDisabled = disabled || lockedOut;
          return (
            <button
              key={option.value}
              type="button"
              role="radio"
              aria-checked={selected}
              disabled={isDisabled}
              onClick={() => choose(option.value)}
              className={cn(
                "flex w-full min-w-0 items-start gap-3 rounded-lg border px-3 py-2.5 text-left transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                selected
                  ? "selection-glass text-foreground"
                  : isDisabled
                    ? "cursor-not-allowed border-border bg-surface-sunken opacity-60"
                    : "cursor-pointer border-border bg-background hover:border-selection-border hover:bg-surface-hover",
              )}
            >
              <span
                aria-hidden
                className={cn(
                  "mt-1 grid size-4 shrink-0 place-items-center rounded-full border",
                  selected
                    ? "border-foreground bg-foreground"
                    : "border-muted-foreground/50 bg-background",
                )}
              >
                {selected && <span className="size-1.5 rounded-full bg-background" />}
              </span>
              <span
                aria-hidden
                className={cn(
                  "mt-0.5 grid size-7 shrink-0 place-items-center rounded-lg",
                  option.tile,
                )}
              >
                <option.Icon className="size-4" />
              </span>
              <span className="min-w-0 flex-1 space-y-0.5">
                <span className="block text-body font-medium leading-tight text-foreground">
                  {option.label}
                </span>
                <span className="block text-label leading-snug text-muted-foreground [overflow-wrap:anywhere]">
                  {option.unavailable ?? option.detail}
                </span>
              </span>
            </button>
          );
        })}
      </div>

      {value.audience === "projects" && (
        <div className="space-y-1.5">
          <p className="text-sm font-medium">{defineSourceText("Projects with access")}</p>
          <ul className="divide-y rounded-lg border">
            {shared.map((project) => {
              // The project you are in keeps access while you are adding from it.
              const locked = project.id === projectId;
              return (
                <li key={project.id} className="flex items-center gap-2 px-3 py-2 text-sm">
                  <IconFolder className="size-4 shrink-0 text-muted-foreground" />
                  <span className="min-w-0 flex-1 truncate">{project.name}</span>
                  {locked ? (
                    <span className="shrink-0 text-xs text-muted-foreground">
                      {defineSourceText("This project")}
                    </span>
                  ) : (
                    <button
                      type="button"
                      aria-label={defineSourceText("Remove {value0}", {
                        value0: project.name,
                      })}
                      disabled={disabled}
                      className="rounded p-0.5 text-muted-foreground hover:bg-surface-hover hover:text-foreground"
                      onClick={() =>
                        onChange({
                          ...value,
                          project_ids: value.project_ids.filter((id) => id !== project.id),
                        })
                      }
                    >
                      <IconX className="size-3.5" />
                    </button>
                  )}
                </li>
              );
            })}
          </ul>
          {!disabled && addable.length > 0 && (
            <select
              aria-label={defineSourceText("Add a project")}
              value=""
              disabled={disabled}
              onChange={(event) =>
                event.target.value &&
                onChange({
                  ...value,
                  project_ids: [...value.project_ids, event.target.value],
                })
              }
              className="h-9 w-full rounded-lg border border-input bg-background px-2.5 text-body text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              <option value="">{defineSourceText("Add a project…")}</option>
              {addable.map((project) => (
                <option key={project.id} value={project.id}>
                  {project.name}
                </option>
              ))}
            </select>
          )}
        </div>
      )}
    </div>
  );
}
