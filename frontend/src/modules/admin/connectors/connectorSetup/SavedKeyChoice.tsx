import type { ReactNode } from "react";
import type { ConnectorTypeSpec, SchemaFormValue } from "@/api/types";
import { defineSourceText } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { SchemaForm } from "../SchemaForm";
import { SetupGuide } from "./SetupGuide";
import type { SavedKeyChoice as SavedKeyChoiceState } from "./useSavedKeyChoice";

/** Type a key, or reuse one already saved on a connection of the same type
 *  in this project. The key fields show only while typing. */
export function SavedKeyChoice({
  choice,
  idPrefix,
  children,
}: {
  choice: SavedKeyChoiceState;
  idPrefix: string;
  children: ReactNode;
}) {
  const notice =
    choice.load === "loading"
      ? {
          role: "status",
          text: defineSourceText("Checking for keys saved in this project…"),
        }
      : choice.load === "error"
        ? {
            role: "alert",
            text: defineSourceText(
              "Could not load the keys saved in this project. You can still type a key.",
            ),
          }
        : null;
  if (notice)
    return (
      <div className="space-y-3">
        <p role={notice.role} className="text-sm">
          {notice.text}
        </p>
        {children}
      </div>
    );
  if (choice.candidates.length === 0) return <>{children}</>;
  const reusing = Boolean(choice.reuseId);
  return (
    <fieldset className="space-y-2">
      <legend className="sr-only">{defineSourceText("Key")}</legend>
      <label
        className={cn(
          "flex cursor-pointer items-center gap-3 rounded-lg border px-3 py-2.5 text-body transition-colors duration-150 focus-within:ring-2 focus-within:ring-ring",
          !reusing
            ? "selection-glass font-medium text-foreground"
            : "border-border bg-background hover:border-selection-border hover:bg-surface-hover",
        )}
      >
        <input
          type="radio"
          className="sr-only"
          name={`${idPrefix}-key-source`}
          checked={!reusing}
          onChange={() => choice.setReuseId("")}
        />
        <span
          aria-hidden
          className={cn(
            "grid size-4 shrink-0 place-items-center rounded-full border",
            !reusing
              ? "border-foreground bg-foreground"
              : "border-muted-foreground/50 bg-background",
          )}
        >
          {!reusing && <span className="size-1.5 rounded-full bg-background" />}
        </span>
        <span>{defineSourceText("Type a key")}</span>
      </label>
      <label
        className={cn(
          "flex cursor-pointer items-center gap-3 rounded-lg border px-3 py-2.5 text-body transition-colors duration-150 focus-within:ring-2 focus-within:ring-ring",
          reusing
            ? "selection-glass font-medium text-foreground"
            : "border-border bg-background hover:border-selection-border hover:bg-surface-hover",
        )}
      >
        <input
          type="radio"
          className="sr-only"
          name={`${idPrefix}-key-source`}
          checked={reusing}
          onChange={() => choice.setReuseId(choice.candidates[0].id)}
        />
        <span
          aria-hidden
          className={cn(
            "grid size-4 shrink-0 place-items-center rounded-full border",
            reusing
              ? "border-foreground bg-foreground"
              : "border-muted-foreground/50 bg-background",
          )}
        >
          {reusing && <span className="size-1.5 rounded-full bg-background" />}
        </span>
        <span>{defineSourceText("Use a key already saved in this project")}</span>
      </label>
      {reusing ? (
        <label className="block space-y-1 pt-1 text-body">
          <span>{defineSourceText("Use the key saved on")}</span>
          <select
            className="h-9 w-full rounded-lg border border-input bg-background px-2.5 text-body focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            value={choice.reuseId}
            onChange={(event) => choice.setReuseId(event.target.value)}
          >
            {choice.candidates.map((source) => (
              <option key={source.id} value={source.id}>
                {source.display_name}
              </option>
            ))}
          </select>
          <span className="block text-label text-muted-foreground">
            {defineSourceText(
              "Lodge copies the key on the server. It is never shown here.",
            )}
          </span>
        </label>
      ) : (
        <div className="pt-1">{children}</div>
      )}
    </fieldset>
  );
}

/** The credentials step for a connector whose key is required. */
export function CredentialsStep({
  spec,
  choice,
  value,
  onChange,
  errors,
}: {
  spec: ConnectorTypeSpec;
  choice: SavedKeyChoiceState;
  value: SchemaFormValue;
  onChange: (value: SchemaFormValue) => void;
  errors: Record<string, string>;
}) {
  return (
    <div className="space-y-3">
      {spec.setup_guide && <SetupGuide guide={spec.setup_guide} />}
      <SavedKeyChoice choice={choice} idPrefix="add-connector-credentials">
        <SchemaForm
          schema={spec.credentials_schema}
          value={value}
          onChange={onChange}
          errors={errors}
          idPrefix="add-connector-credentials"
        />
      </SavedKeyChoice>
      {!spec.setup_guide && spec.documentation_url && (
        <a
          className="text-xs underline"
          href={spec.documentation_url}
          target="_blank"
          rel="noopener noreferrer"
        >
          {defineSourceText("Where to find account access")}
        </a>
      )}
    </div>
  );
}

/** A connector that works without a key but can take one. The summary names
 *  a chosen saved key, so that choice stays visible when folded away. */
export function OptionalKeyDetails({
  spec,
  choice,
  value,
  onChange,
}: {
  spec: ConnectorTypeSpec;
  choice: SavedKeyChoiceState;
  value: SchemaFormValue;
  onChange: (value: SchemaFormValue) => void;
}) {
  const reused = choice.reusedSource;
  return (
    <details className="border-t pt-3">
      <summary className="cursor-pointer text-sm">
        {reused
          ? defineSourceText("Using the key saved on {name}", {
              name: reused.display_name,
            })
          : defineSourceText("Use my own provider account")}
      </summary>
      <div className="pt-3">
        <SavedKeyChoice choice={choice} idPrefix="optional-credentials">
          <SchemaForm
            schema={spec.credentials_schema}
            value={value}
            onChange={onChange}
            idPrefix="optional-credentials"
          />
        </SavedKeyChoice>
      </div>
    </details>
  );
}
