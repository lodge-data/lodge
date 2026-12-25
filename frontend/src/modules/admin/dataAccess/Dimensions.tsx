import { defineSourceText as i18nT } from "@/lib/i18n";
import { useCallback, useEffect, useRef, useState } from "react";
import { AuthorityEditor } from "./AuthorityEditor";
import { CombineDimensionsWalkthrough } from "./CombineDimensionsWalkthrough";
import { DimensionCreateWalkthrough } from "./DimensionCreateWalkthrough";
import { sharedBadge } from "./vocabulary";
import { IconGitMerge, IconPlus, IconTrash } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import { useConfirm } from "@/providers/ConfirmProvider";
import {
  accessRequest,
  messageOf,
  type AccessContext,
  type AccessKey,
  type Authority,
  type Dimension,
  type Options,
} from "./api";
import { dataTable } from "@/components/ui/data-list";
import { EmptyState } from "@/components/ui/empty-state";
import { fieldClass } from "@/components/ui/field";
import { IconAction } from "@/components/ui/icon-action";
import { InlineRename } from "@/components/ui/inline-rename";
import { ListPane, ListPaneItem } from "@/components/ui/list-pane";
import { Detail, PageHeader, Pane } from "@/components/ui/page-header";
import { Pill } from "@/components/ui/pill";
import { RowRemoveAction } from "@/components/ui/row-actions";
import { ErrorNote, Section } from "@/components/ui/section";

export function AccessDimensions({
  context,
  editable,
  appoint,
  options,
}: {
  context: AccessContext;
  editable: boolean;
  appoint: boolean;
  options: Options;
}) {
  const confirm = useConfirm();
  const [dimensions, setDimensions] = useState<Dimension[]>([]);
  const [selected, setSelected] = useState("");
  const [keys, setKeys] = useState<AccessKey[]>([]);
  const [authorities, setAuthorities] = useState<Authority[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [value, setValue] = useState("");
  const [sealed, setSealed] = useState(false);
  const [creating, setCreating] = useState(false);
  const [combining, setCombining] = useState(false);
  const [query, setQuery] = useState("");
  const load = useCallback(async () => {
    const data = await accessRequest<{ dimensions: Dimension[] }>(
      context,
      "/dimensions",
    );
    setDimensions(data.dimensions);
    setSelected((current) =>
      data.dimensions.some((d) => d.id === current)
        ? current
        : (data.dimensions[0]?.id ?? ""),
    );
  }, [context]);
  const detailSelection = `${context.tenantId}:${context.projectId}:${selected}`;
  const activeDetail = useRef(detailSelection);
  activeDetail.current = detailSelection;
  const detail = useCallback(async () => {
    const expected = detailSelection;
    if (!selected) {
      setKeys([]);
      setAuthorities([]);
      return;
    }
    const [items, holders] = await Promise.all([
      (async () => {
        const keys: AccessKey[] = [];
        let offset = 0;
        while (true) {
          const page = await accessRequest<{
            keys: AccessKey[];
            total: number;
          }>(
            context,
            `/dimensions/${selected}/keys?limit=200&offset=${offset}`,
          );
          keys.push(...page.keys);
          offset += page.keys.length;
          if (offset >= page.total || page.keys.length === 0) return { keys };
        }
      })(),
      accessRequest<{ authorities: Authority[] }>(context, "/authorities"),
    ]);
    if (activeDetail.current !== expected) return;
    setKeys(items.keys);
    setAuthorities(
      holders.authorities.filter((a) => a.dimension_id === selected),
    );
  }, [context, selected, detailSelection]);
  useEffect(() => {
    void load().catch((e) => setError(messageOf(e)));
  }, [load]);
  useEffect(() => {
    let live = true;
    void detail().catch((e) => {
      if (live) setError(messageOf(e));
    });
    return () => {
      live = false;
    };
  }, [detail]);
  const act = async (run: () => Promise<unknown>) => {
    setBusy(true);
    setError("");
    try {
      await run();
      await load();
      await detail();
    } catch (e) {
      setError(messageOf(e));
    } finally {
      setBusy(false);
    }
  };
  const current = dimensions.find((d) => d.id === selected);
  const needle = query.trim().toLowerCase();
  const visible = needle
    ? dimensions.filter((d) => d.name.toLowerCase().includes(needle))
    : dimensions;
  const marking = current?.kind === "marking";
  const remove = (path: string, title: string, description: string) =>
    void (async () => {
      if (
        await confirm({
          title,
          description,
          confirmLabel: i18nT("Delete"),
          variant: "destructive",
        })
      )
        void act(() => accessRequest(context, path, "DELETE"));
    })();
  return (
    <Pane>
      <ListPane
        label={i18nT("Dimensions")}
        query={query}
        onQuery={setQuery}
        action={
          editable && (
            <span className="flex items-center gap-0.5">
              <IconAction
                label={i18nT("Combine dimensions")}
                tooltip={i18nT(
                  "Combine dimensions of several projects into one shared by the whole organization",
                )}
                size="row"
                onClick={() => setCombining(true)}
              >
                <IconGitMerge size={14} />
              </IconAction>
              <Button
                size="sm"
                variant="ghost"
                className="h-6 gap-1 px-1.5 text-xs"
                onClick={() => setCreating(true)}
              >
                <IconPlus size={13} />
                {i18nT("New")}
              </Button>
            </span>
          )
        }
      >
        {visible.map((dimension) => (
          <ListPaneItem
            key={dimension.id}
            selected={selected === dimension.id}
            onSelect={() => {
              setSelected(dimension.id);
              setSealed(false);
            }}
            title={dimension.name}
            meta={
              <span className="flex items-center gap-1.5">
                {sharedBadge(dimension) && (
                  <Pill tone="accent">{sharedBadge(dimension)}</Pill>
                )}
                {dimension.kind === "marking"
                  ? i18nT("Marking")
                  : dimension.key_count}
              </span>
            }
          />
        ))}
        {dimensions.length > 0 && visible.length === 0 && (
          <p className="px-2.5 py-2 text-xs text-muted-foreground">
            {i18nT("No dimensions match.")}
          </p>
        )}
      </ListPane>
      <Detail>
        <ErrorNote>{error}</ErrorNote>
        {!current ? (
          <EmptyState
            title={i18nT("No dimensions yet")}
            description={i18nT(
              "Until you add one, everyone who can open this project sees all of its records.",
            )}
          />
        ) : (
          <>
            <PageHeader
              title={
                <InlineRename
                  value={current.name}
                  label={i18nT("Dimension name")}
                  disabled={!editable || busy}
                  onSave={(next) =>
                    void act(() =>
                      accessRequest(
                        context,
                        `/dimensions/${selected}`,
                        "PATCH",
                        {
                          name: next,
                        },
                      ),
                    )
                  }
                />
              }
              meta={
                <>
                  <Pill tone={marking ? "warn" : "accent"}>
                    {marking
                      ? i18nT("Sensitivity marking")
                      : i18nT("Divides data")}
                  </Pill>
                  <code className="text-caption text-muted-foreground">
                    {current.tenant_wide && current.tenant_key
                      ? current.tenant_key
                      : current.key}
                  </code>
                  {sharedBadge(current) && (
                    <Pill tone="accent">{sharedBadge(current)}</Pill>
                  )}
                  {current.case_sensitive && (
                    <Pill>{i18nT("Case-sensitive values")}</Pill>
                  )}
                </>
              }
              description={
                marking
                  ? i18nT(
                      "A person must be cleared for every label on a record to see it.",
                    )
                  : i18nT(
                      "A person sees a record when they hold at least one of the record's keys in this dimension.",
                    )
              }
              actions={
                editable && (
                  <Button
                    size="sm"
                    variant="ghost"
                    className="text-muted-foreground hover:text-destructive"
                    disabled={busy}
                    onClick={() =>
                      remove(
                        `/dimensions/${selected}`,
                        i18nT("Delete dimension?"),
                        current.name,
                      )
                    }
                  >
                    <IconTrash size={14} />
                    {i18nT("Delete")}
                  </Button>
                )
              }
            />
            <Section
              flush
              title={marking ? i18nT("Labels") : i18nT("Keys")}
              description={
                marking
                  ? i18nT("Each label is one clearance a person can hold.")
                  : i18nT(
                      "The values records and people can carry, like Quality or Toledo.",
                    )
              }
              actions={<Pill>{keys.length}</Pill>}
            >
              {keys.length === 0 ? (
                <p className="px-4 py-6 text-center text-xs text-muted-foreground">
                  {marking ? i18nT("No labels yet.") : i18nT("No keys yet.")}
                </p>
              ) : (
                <div className="max-h-96 overflow-y-auto">
                  <table className={dataTable.root}>
                    <thead className={dataTable.head}>
                      <tr>
                        <th className={dataTable.th}>{i18nT("Name")}</th>
                        <th className={dataTable.th}>{i18nT("Value")}</th>
                        <th className={`${dataTable.th} w-10`}>
                          <span className="sr-only">{i18nT("Actions")}</span>
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      {keys.map((item) => (
                        <tr key={item.id} className={dataTable.row}>
                          <td className={dataTable.td}>
                            <span className="flex items-center gap-2">
                              <InlineRename
                                value={item.name}
                                label={i18nT("Key name")}
                                disabled={!editable || busy}
                                onSave={(next) =>
                                  void act(() =>
                                    accessRequest(
                                      context,
                                      `/dimensions/${selected}/keys/${item.id}`,
                                      "PATCH",
                                      { name: next },
                                    ),
                                  )
                                }
                              />
                              {item.sealed && (
                                <Pill tone="warn">
                                  {i18nT("Two-person removal")}
                                </Pill>
                              )}
                            </span>
                          </td>
                          <td
                            className={`${dataTable.td} font-mono text-xs text-muted-foreground`}
                          >
                            {item.value}
                          </td>
                          <td className={`${dataTable.td} text-right`}>
                            {editable && (
                              <RowRemoveAction
                                label={i18nT("Delete {name}", {
                                  name: item.name,
                                })}
                                disabled={busy}
                                onClick={() =>
                                  remove(
                                    `/dimensions/${selected}/keys/${item.id}`,
                                    i18nT("Delete key?"),
                                    item.name,
                                  )
                                }
                              />
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
              {editable && (
                <form
                  className="flex min-w-0 flex-wrap items-center gap-2 border-t bg-surface-sunken px-4 py-3"
                  onSubmit={(event) => {
                    event.preventDefault();
                    void act(async () => {
                      await accessRequest(
                        context,
                        `/dimensions/${selected}/keys`,
                        "POST",
                        { value, sealed: marking && sealed },
                      );
                      setValue("");
                      setSealed(false);
                    });
                  }}
                >
                  <input
                    className={`${fieldClass} max-w-xs flex-1`}
                    aria-label={i18nT("New key value")}
                    placeholder={
                      marking
                        ? i18nT("New label, like pii")
                        : i18nT("New key, like quality")
                    }
                    value={value}
                    onChange={(e) => setValue(e.target.value)}
                    required
                  />
                  {marking && (
                    <label className="flex items-center gap-1.5 text-xs text-muted-foreground">
                      <input
                        type="checkbox"
                        checked={sealed}
                        onChange={(event) => setSealed(event.target.checked)}
                      />
                      {i18nT("Removing it needs two people")}
                    </label>
                  )}
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={busy || !value.trim()}
                  >
                    <IconPlus size={13} />
                    {marking ? i18nT("Add label") : i18nT("Add key")}
                  </Button>
                </form>
              )}
            </Section>
            <AuthorityEditor
              key={selected}
              context={context}
              selected={selected}
              keys={keys}
              authorities={authorities}
              appoint={appoint}
              busy={busy}
              options={options}
              act={act}
            />
          </>
        )}
      </Detail>
      {creating && (
        <DimensionCreateWalkthrough
          context={context}
          onClose={() => setCreating(false)}
          onCreated={(created) => {
            setSelected(created.id);
            void act(async () => undefined);
          }}
        />
      )}
      {combining && (
        <CombineDimensionsWalkthrough
          tenantId={context.tenantId}
          onClose={() => setCombining(false)}
          onCombined={() => void act(async () => undefined)}
        />
      )}
    </Pane>
  );
}
