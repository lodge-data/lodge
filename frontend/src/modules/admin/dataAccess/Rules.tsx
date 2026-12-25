import { defineSourceText as i18nT } from "@/lib/i18n";
import { useCallback, useEffect, useMemo, useState } from "react";
import { IconPlus, IconTrash } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import { useConfirm } from "@/providers/ConfirmProvider";
import {
  accessRequest,
  messageOf,
  type AccessContext,
  type AccessKey,
  type Definition,
  type Dimension,
  type Options,
  type SavedRule,
} from "./api";
import { AccessJobResult, AccessWork } from "./Jobs";
import { running, useAccessJob } from "./jobState";
import { InputApprovals } from "./InputApprovals";
import { RuleFields } from "./RuleFields";
import { sharedGroups, sharedItemTitle } from "./ruleGroups";
import { SealedReview } from "./SealedReview";
import { EmptyState } from "@/components/ui/empty-state";
import { Field, fieldClass } from "@/components/ui/field";
import { ListPane, ListPaneItem } from "@/components/ui/list-pane";
import { Detail, PageHeader, Pane } from "@/components/ui/page-header";
import { Pill } from "@/components/ui/pill";
import { ErrorNote, Section } from "@/components/ui/section";

const initial = (kind: Definition["kind"]): Definition => ({
  kind,
  selector:
    kind === "classification"
      ? { asset_kinds: ["entity"], entity_types: [], conditions: [] }
      : { source: "direct", principal_kind: "user", principal_id: "" },
  scopes: [],
  ...(kind === "classification"
    ? { markings: [], properties: [] }
    : { clearances: [] }),
});

export function AccessRules({
  context,
  editable,
  check,
  options,
}: {
  context: AccessContext;
  editable: boolean;
  check: boolean;
  options: Options;
}) {
  const confirm = useConfirm();
  const [rules, setRules] = useState<SavedRule[]>([]);
  const [selected, setSelected] = useState<SavedRule | null>(null);
  const [draft, setDraft] = useState<Definition>(initial("classification"));
  const [name, setName] = useState("");
  const [enabled, setEnabled] = useState(true);
  const [dimensions, setDimensions] = useState<Dimension[]>([]);
  const [markingKeys, setMarkingKeys] = useState<AccessKey[]>([]);
  const [error, setError] = useState("");
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState(false);
  const [previewId, setPreviewId] = useState<string | null>(null);
  const { job: preview, error: jobError } = useAccessJob(context, previewId);
  const load = useCallback(async () => {
    const data = await accessRequest<{ rules: SavedRule[] }>(context, "/rules");
    setRules(data.rules);
  }, [context]);
  useEffect(() => {
    let live = true;
    void (async () => {
      const data = await accessRequest<{ dimensions: Dimension[] }>(
        context,
        "/dimensions",
      );
      const keys: AccessKey[] = [];
      for (const dimension of data.dimensions.filter(
        (item) => item.kind === "marking",
      )) {
        let offset = 0;
        while (true) {
          const page = await accessRequest<{
            keys: AccessKey[];
            total: number;
          }>(
            context,
            `/dimensions/${dimension.id}/keys?limit=200&offset=${offset}`,
          );
          keys.push(
            ...page.keys.map((key) => ({ ...key, dimension_id: dimension.id })),
          );
          offset += page.keys.length;
          if (offset >= page.total || page.keys.length === 0) break;
        }
      }
      if (live) {
        setDimensions(data.dimensions);
        setMarkingKeys(keys);
      }
      await load();
    })().catch((e) => {
      if (live) setError(messageOf(e));
    });
    return () => {
      live = false;
    };
  }, [context, load]);
  useEffect(() => {
    if (!rules.some((rule) => rule.application && running(rule.application)))
      return;
    const timer = setTimeout(
      () => void load().catch((e) => setError(messageOf(e))),
      1500,
    );
    return () => clearTimeout(timer);
  }, [rules, load]);
  const open = (
    rule: SavedRule | null,
    kind: Definition["kind"] = "classification",
  ) => {
    setSelected(rule);
    setDraft(rule ? structuredClone(rule.definition) : initial(kind));
    setName(rule?.name ?? "");
    setEnabled(rule?.enabled ?? true);
    setError("");
    setPreviewId(null);
  };
  const act = async (run: () => Promise<void>) => {
    setBusy(true);
    setError("");
    try {
      await run();
    } catch (e) {
      setError(messageOf(e));
    } finally {
      setBusy(false);
    }
  };
  const canEdit =
    editable &&
    !["direct:", "sharing:", "audience:", "marking-clearance:"].some((prefix) =>
      selected?.managed_for?.startsWith(prefix),
    );
  const save = async () => {
    const saved = await accessRequest<SavedRule>(
      context,
      selected ? `/rules/${selected.id}` : "/rules",
      selected ? "PUT" : "POST",
      {
        name,
        enabled,
        definition: draft,
        ...(selected ? { expected_version: selected.version } : {}),
      },
    );
    await load();
    open(saved);
  };
  const statusOf = (rule: SavedRule) =>
    rule.enabled
      ? (rule.application?.status ??
        (rule.applied_version === rule.version
          ? i18nT("Applied")
          : i18nT("Queued")))
      : i18nT("Disabled");
  const needle = query.trim().toLowerCase();
  const groups = useMemo(() => {
    const visible = needle
      ? rules.filter((rule) =>
          (rule.shared_item
            ? `${rule.name} ${sharedItemTitle(rule.shared_item)}`
            : rule.name
          )
            .toLowerCase()
            .includes(needle),
        )
      : rules;
    return {
      visibleCount: visible.length,
      list: [
        {
          key: "classification",
          title: i18nT("Labels records"),
          items: visible.filter((rule) => rule.kind !== "grant"),
        },
        {
          key: "grant",
          title: i18nT("Gives people keys"),
          items: visible.filter(
            (rule) => rule.kind === "grant" && !rule.shared_item,
          ),
        },
        ...sharedGroups(visible),
      ],
    };
  }, [rules, needle]);
  const grant = draft.kind === "grant";
  const showEditor = selected !== null || editable;
  const status = selected ? statusOf(selected) : "";
  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
      <Pane>
        <ListPane
          label={i18nT("Rules")}
          query={query}
          onQuery={setQuery}
          footer={
            editable && (
              <div className="grid gap-1.5">
                <Button
                  size="sm"
                  variant="outline"
                  className="justify-start gap-1.5"
                  onClick={() => open(null)}
                >
                  <IconPlus size={13} />
                  {i18nT("New classification rule")}
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  className="justify-start gap-1.5"
                  onClick={() => open(null, "grant")}
                >
                  <IconPlus size={13} />
                  {i18nT("New grant rule")}
                </Button>
              </div>
            )
          }
        >
          {groups.list.map(
            (group) =>
              group.items.length > 0 && (
                <div key={group.key} className="mb-2">
                  <p className="px-2.5 pt-2 pb-1 text-caption font-medium text-muted-foreground">
                    {group.title}
                  </p>
                  {group.items.map((rule) => (
                    <ListPaneItem
                      key={rule.id}
                      selected={selected?.id === rule.id}
                      onSelect={() => open(rule)}
                      title={rule.name}
                      meta={statusOf(rule)}
                    />
                  ))}
                </div>
              ),
          )}
          {rules.length === 0 && (
            <p className="px-2.5 py-2 text-xs text-muted-foreground">
              {i18nT("No rules yet.")}
            </p>
          )}
          {rules.length > 0 && groups.visibleCount === 0 && (
            <p className="px-2.5 py-2 text-xs text-muted-foreground">
              {i18nT("No rules match.")}
            </p>
          )}
        </ListPane>
        <Detail>
          <ErrorNote>{error || jobError}</ErrorNote>
          {!showEditor ? (
            <EmptyState
              title={i18nT("Select a rule")}
              description={i18nT(
                "Classification rules decide which records carry which keys. Grant rules decide which people hold which keys.",
              )}
            />
          ) : (
            <form
              className="contents"
              onSubmit={(event) => {
                event.preventDefault();
                void act(save);
              }}
            >
              <PageHeader
                title={
                  name ||
                  (grant
                    ? i18nT("New grant rule")
                    : i18nT("New classification rule"))
                }
                meta={
                  <>
                    <Pill tone="accent">
                      {grant
                        ? i18nT("Gives people keys")
                        : i18nT("Labels records")}
                    </Pill>
                    {selected && (
                      <Pill tone={enabled ? "good" : "neutral"}>{status}</Pill>
                    )}
                  </>
                }
                description={
                  grant
                    ? i18nT(
                        "A grant rule gives the keys below to the people it selects. It keeps applying as people and records change.",
                      )
                    : i18nT(
                        "A classification rule puts the keys below on the records it selects. It keeps applying as records change.",
                      )
                }
                actions={
                  <>
                    {selected && canEdit && (
                      <>
                        <Button
                          type="button"
                          size="sm"
                          variant="outline"
                          disabled={busy}
                          onClick={() =>
                            void act(async () => {
                              await accessRequest(
                                context,
                                `/rules/${selected.id}/apply`,
                                "POST",
                              );
                              await load();
                            })
                          }
                        >
                          {i18nT("Reapply")}
                        </Button>
                        <Button
                          type="button"
                          size="sm"
                          variant="ghost"
                          className="gap-1 text-destructive hover:text-destructive"
                          disabled={busy}
                          onClick={async () => {
                            if (
                              await confirm({
                                title: i18nT("Delete rule?"),
                                description: selected.name,
                                confirmLabel: i18nT("Delete"),
                                variant: "destructive",
                              })
                            )
                              void act(async () => {
                                await accessRequest(
                                  context,
                                  `/rules/${selected.id}`,
                                  "DELETE",
                                );
                                await load();
                                open(null);
                              });
                          }}
                        >
                          <IconTrash size={13} />
                          {i18nT("Delete rule")}
                        </Button>
                      </>
                    )}
                    {canEdit && (
                      <Button size="sm" disabled={busy}>
                        {i18nT("Save rule")}
                      </Button>
                    )}
                  </>
                }
              />
              {selected?.managed_for?.startsWith("direct:") && (
                <p className="rounded-lg border bg-muted/40 px-3 py-2 text-xs text-muted-foreground">
                  {i18nT("Managed grants are edited on the People page.")}
                </p>
              )}
              {selected?.shared_item && (
                <p className="rounded-lg border bg-muted/40 px-3 py-2 text-xs text-muted-foreground">
                  {i18nT(
                    "This rule comes from sharing {item}. Change who it is shared with from that item's Share dialog.",
                    { item: sharedItemTitle(selected.shared_item) },
                  )}
                </p>
              )}
              <Section title={i18nT("Name and status")}>
                <div className="flex flex-wrap items-end gap-4">
                  <Field
                    label={i18nT("Rule name")}
                    className="min-w-56 flex-1 sm:max-w-md"
                  >
                    <input
                      className={fieldClass}
                      aria-label={i18nT("Rule name")}
                      placeholder={i18nT("Rule name")}
                      value={name}
                      onChange={(e) => setName(e.target.value)}
                      required
                      readOnly={!canEdit}
                    />
                  </Field>
                  <label className="flex h-8 items-center gap-2 text-meta">
                    <input
                      type="checkbox"
                      checked={enabled}
                      disabled={!canEdit}
                      onChange={(e) => setEnabled(e.target.checked)}
                    />
                    {i18nT("Rule is on")}
                  </label>
                </div>
              </Section>
              <fieldset disabled={!canEdit || busy} className="min-w-0">
                <RuleFields
                  context={context}
                  targetEditable={!selected}
                  definition={draft}
                  onChange={setDraft}
                  dimensions={dimensions}
                  markingKeys={markingKeys}
                  options={options}
                />
              </fieldset>
              {(check || preview) && (
                <Section
                  title={i18nT("Preview of impact")}
                  description={i18nT(
                    "See which records or people this rule would change before you save it.",
                  )}
                  actions={
                    <>
                      {preview && running(preview) && (
                        <Button
                          type="button"
                          size="sm"
                          variant="ghost"
                          onClick={() =>
                            void act(async () => {
                              await accessRequest(
                                context,
                                `/jobs/${preview.id}/cancel`,
                                "POST",
                              );
                            })
                          }
                        >
                          {i18nT("Cancel")}
                        </Button>
                      )}
                      {check && (
                        <Button
                          type="button"
                          size="sm"
                          variant="outline"
                          disabled={busy || running(preview)}
                          onClick={() =>
                            void act(async () => {
                              const job = await accessRequest<{
                                job_id: string;
                              }>(context, "/rules/preview", "POST", {
                                definition: draft,
                                rule_id: selected?.id ?? null,
                              });
                              setPreviewId(job.job_id);
                            })
                          }
                        >
                          {i18nT("Preview impact")}
                        </Button>
                      )}
                    </>
                  }
                >
                  {preview ? (
                    <div className="grid gap-3 text-xs">
                      <div className="flex items-center gap-2">
                        <Pill>{preview.status}</Pill>
                        <span className="text-muted-foreground">
                          {preview.processed} {i18nT("processed")}
                        </span>
                      </div>
                      <ErrorNote>{preview.error}</ErrorNote>
                      <AccessJobResult job={preview} options={options} />
                    </div>
                  ) : (
                    <p className="text-center text-xs text-muted-foreground">
                      {i18nT("No preview yet.")}
                    </p>
                  )}
                </Section>
              )}
              {selected && (
                <InputApprovals
                  context={context}
                  rule={selected}
                  editable={editable}
                  options={options}
                />
              )}
            </form>
          )}
          <SealedReview
            context={context}
            editable={editable}
            keys={markingKeys}
          />
          <AccessWork context={context} editable={editable} />
        </Detail>
      </Pane>
    </div>
  );
}
