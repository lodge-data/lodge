import { cn } from "@/lib/utils";
import { defineSourceText } from "@/lib/i18n";
import { formatWhen, humanize } from "./operationsRuntimeFormat";
import type { OperationalModel, RuntimeObject, StatePill } from "./types";

export function LifecycleBoard({
  states,
  objects,
  model,
  objectType,
  selectedObjectId,
  focusedState,
  onSelect,
}: {
  states: StatePill[];
  objects: RuntimeObject[];
  model: OperationalModel | null;
  objectType: string;
  selectedObjectId: string | null;
  focusedState: string | null;
  onSelect: (id: string) => void;
}) {
  const knownStates = new Set(states.map((state) => state.name));
  const columns = [
    ...states.map((state) => ({
      state,
      objects: objects.filter((object) => object.state === state.name),
    })),
    ...(!objects.some(
      (object) => object.state === null || !knownStates.has(object.state),
    )
      ? []
      : [
          {
            state: {
              name: "__other__",
              display_name: "Other",
              terminal: false,
            },
            objects: objects.filter(
              (object) =>
                object.state === null || !knownStates.has(object.state),
            ),
          },
        ]),
  ];
  const actions = (model?.actions ?? []).filter(
    (action) =>
      action.target_entity_type === objectType && action.status === "active",
  );
  return (
    <div className="min-h-0 flex-1 overflow-x-auto overflow-y-hidden bg-muted/10 p-2">
      <div className="flex h-full min-w-full w-max gap-2">
        {columns.map(({ state, objects: stateObjects }) => {
          const available = actions.filter(
            (action) =>
              !action.allowed_source_states.length ||
              action.allowed_source_states.includes(state.name),
          );
          return (
            <section
              key={state.name}
              className={cn(
                "flex h-full min-w-64 flex-1 flex-col border bg-background",
                focusedState === state.name
                  ? "selection-glass"
                  : "border-border",
                focusedState && focusedState !== state.name && "opacity-55",
              )}
            >
              <header
                className="flex h-10 shrink-0 items-center gap-2 border-b border-border px-2.5"
                style={
                  state.color
                    ? { borderTop: `3px solid ${state.color}` }
                    : undefined
                }
              >
                <span className="min-w-0 flex-1 truncate text-xs font-semibold">
                  {state.display_name}
                </span>
                <span className="font-mono text-caption text-muted-foreground">
                  {stateObjects.length}
                </span>
              </header>
              <div className="min-h-0 flex-1 space-y-1.5 overflow-y-auto p-1.5">
                {stateObjects.map((object) => (
                  <LifecycleCard
                    key={object.id}
                    object={object}
                    selected={selectedObjectId === object.id}
                    onSelect={onSelect}
                  />
                ))}
                {!stateObjects.length ? (
                  <div className="border border-dashed border-border px-2 py-5 text-center text-caption text-muted-foreground">
                    {defineSourceText("No work items")}
                  </div>
                ) : null}
              </div>
              {available.length ? (
                <footer className="shrink-0 border-t border-border px-2 py-1.5 text-caption text-muted-foreground">
                  {available
                    .slice(0, 2)
                    .map((action) => action.display_name)
                    .join(" · ")}
                  {available.length > 2 ? ` · +${available.length - 2}` : ""}
                </footer>
              ) : null}
            </section>
          );
        })}
      </div>
    </div>
  );
}

function LifecycleCard({
  object,
  selected,
  onSelect,
}: {
  object: RuntimeObject;
  selected: boolean;
  onSelect: (id: string) => void;
}) {
  const executing = object.latest_operation?.status === "executing";
  return (
    <button
      type="button"
      aria-pressed={selected}
      onClick={() => onSelect(object.id)}
      className={cn(
        "block w-full border px-2.5 py-2 text-left shadow-sm hover:bg-surface-hover",
        selected ? "selection-glass" : "border-border",
        executing && "border-l-4 border-l-violet-500",
      )}
    >
      <div className="truncate text-xs font-semibold">
        {object.canonical_name ?? defineSourceText("Restricted item")}
      </div>
      <PropertyPreview properties={object.properties} />
      <div className="mt-1.5 flex items-center justify-between gap-2 text-caption text-muted-foreground">
        <span className="truncate">
          {executing
            ? "Executing"
            : object.latest_operation
              ? humanize(object.latest_operation.status)
              : `Updated ${formatWhen(object.updated_at)}`}
        </span>
        {object.pending_approval_count ? (
          <span className="shrink-0 text-amber-700 dark:text-amber-300">
            {object.pending_approval_count} review
          </span>
        ) : null}
      </div>
    </button>
  );
}

function PropertyPreview({
  properties,
}: {
  properties: Record<string, unknown>;
}) {
  const entries = Object.entries(properties)
    .filter(([, value]) =>
      ["string", "number", "boolean"].includes(typeof value),
    )
    .slice(0, 2);
  if (!entries.length) return null;
  return (
    <dl className="mt-1 space-y-0.5">
      {entries.map(([key, value]) => (
        <div
          key={key}
          className="grid grid-cols-[5.5rem_minmax(0,1fr)] gap-1 text-caption"
        >
          <dt className="truncate text-muted-foreground">{humanize(key)}</dt>
          <dd className="truncate">{String(value)}</dd>
        </div>
      ))}
    </dl>
  );
}

export function LifecycleTable({
  objects,
  selectedObjectId,
  onSelect,
}: {
  objects: RuntimeObject[];
  selectedObjectId: string | null;
  onSelect: (id: string) => void;
}) {
  if (!objects.length) return <EmptyObjects />;
  return (
    <div className="min-h-0 flex-1 overflow-auto">
      <table className="w-full table-fixed text-xs">
        <thead className="sticky top-0 z-10 bg-background text-left text-caption uppercase tracking-wide text-muted-foreground">
          <tr className="border-b border-border">
            <th className="w-[34%] px-3 py-2 font-medium">{defineSourceText("Item")}</th>
            <th className="w-[18%] px-3 py-2 font-medium">State</th>
            <th className="w-[25%] px-3 py-2 font-medium">Latest activity</th>
            <th className="w-[10%] px-3 py-2 font-medium">Review</th>
            <th className="px-3 py-2 font-medium">Updated</th>
          </tr>
        </thead>
        <tbody>
          {objects.map((object) => (
            <tr
              key={object.id}
              tabIndex={0}
              className={cn(
                "cursor-pointer border-b border-border/70 hover:bg-surface-hover focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring",
                selectedObjectId === object.id && "bg-surface-selected",
              )}
              onClick={() => onSelect(object.id)}
              onKeyDown={(event) => {
                if (event.key === "Enter" || event.key === " ") {
                  event.preventDefault();
                  onSelect(object.id);
                }
              }}
            >
              <td className="truncate px-3 py-2 font-medium">
                {object.canonical_name ?? defineSourceText("Restricted item")}
              </td>
              <td className="truncate px-3 py-2">
                {object.state_display_name}
              </td>
              <td className="truncate px-3 py-2 text-muted-foreground">
                {object.latest_operation?.operation_display_name ?? "No runs"}
              </td>
              <td className="px-3 py-2">
                {object.pending_approval_count || "—"}
              </td>
              <td className="truncate px-3 py-2 text-muted-foreground">
                {formatWhen(object.updated_at)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function EmptyObjects() {
  return (
    <div className="flex min-h-0 flex-1 items-center justify-center p-6 text-xs text-muted-foreground">
      {defineSourceText("No work items match this view.")}
    </div>
  );
}
