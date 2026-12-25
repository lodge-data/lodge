import { useEffect, useMemo, useState } from "react";
import { IconPencil, IconPlus, IconTrash } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import { defineSourceText as i18nT } from "@/lib/i18n";
import { useConfirm } from "@/providers/ConfirmProvider";
import { accessRequest, messageOf, type Named } from "../api";
import { keyPath, markingRequest, operationName, type Marking } from "./api";
import { MarkingAssignments } from "./Assignments";
import { MarkingAuthorities } from "./Authorities";
import { MarkingClearances } from "./Clearances";
import { MarkingEditor } from "./MarkingEditor";
import { MyMarkingApprovals } from "./MyApprovals";
import { PageControls } from "./PageControls";
import { EmptyState } from "@/components/ui/empty-state";
import { Field, fieldClass } from "@/components/ui/field";
import { InlineRename } from "@/components/ui/inline-rename";
import { ListPane, ListPaneItem } from "@/components/ui/list-pane";
import { Detail, PageHeader, Pane } from "@/components/ui/page-header";
import { Pill } from "@/components/ui/pill";
import { ErrorNote, Section } from "@/components/ui/section";

export function MarkingConfiguration({
  tenantId,
  read,
  write,
  appoint,
}: {
  tenantId: string | null;
  read: boolean;
  write: boolean;
  appoint: boolean;
}) {
  const [projects, setProjects] = useState<Named[]>([]);
  const [project, setProject] = useState("");
  const [projectOffset, setProjectOffset] = useState(0);
  const [projectTotal, setProjectTotal] = useState(0);
  const [items, setItems] = useState<Marking[]>([]);
  const [selected, setSelected] = useState("");
  const [offset, setOffset] = useState(0);
  const [total, setTotal] = useState(0);
  const [refresh, setRefresh] = useState(0);
  const [editing, setEditing] = useState<Marking | "new" | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [query, setQuery] = useState("");
  const confirm = useConfirm();
  const context = useMemo(
    () => ({ projectId: project, tenantId }),
    [project, tenantId],
  );
  useEffect(() => {
    let live = true;
    void markingRequest<{ projects: Named[]; total: number }>(
      tenantId,
      `/projects?limit=25&offset=${projectOffset}`,
    )
      .then((page) => {
        if (live) {
          setProjects(page.projects);
          setProjectTotal(page.total);
          setProject((id) =>
            page.projects.some((item) => item.id === id)
              ? id
              : page.projects[0]?.id || "",
          );
          setError("");
        }
      })
      .catch((e) => {
        if (live) setError(messageOf(e));
      });
    return () => {
      live = false;
    };
  }, [tenantId, projectOffset]);
  useEffect(() => {
    setSelected("");
    setItems([]);
    setOffset(0);
  }, [project]);
  useEffect(() => {
    if (!project || !read) return;
    let live = true;
    void accessRequest<{ markings: Marking[]; total: number }>(
      context,
      `/markings?limit=25&offset=${offset}`,
    )
      .then((page) => {
        if (live) {
          setItems(page.markings);
          setTotal(page.total);
          setSelected((id) =>
            page.markings.some((item) => item.id === id)
              ? id
              : page.markings[0]?.id || "",
          );
          setError("");
        }
      })
      .catch((e) => {
        if (live) setError(messageOf(e));
      });
    return () => {
      live = false;
    };
  }, [context, project, read, offset, refresh]);
  const selectedMarking = items.find((item) => item.id === selected);
  const needle = query.trim().toLowerCase();
  const visible = needle
    ? items.filter((item) => item.name.toLowerCase().includes(needle))
    : items;
  const remove = async (item: Marking) => {
    setBusy(true);
    setError("");
    try {
      await accessRequest(context, keyPath(item.id), "DELETE");
      setItems((rows) => rows.filter((row) => row.id !== item.id));
      setSelected("");
      setRefresh((v) => v + 1);
    } catch (e) {
      setError(messageOf(e));
    } finally {
      setBusy(false);
    }
  };
  const confirmRemove = async (item: Marking) => {
    if (
      await confirm({
        title: i18nT("Delete marking?"),
        description: item.name,
        confirmLabel: i18nT("Delete"),
        variant: "destructive",
      })
    )
      await remove(item);
  };
  const rename = async (item: Marking, name: string) => {
    setBusy(true);
    setError("");
    try {
      const result = await accessRequest<Marking>(
        context,
        keyPath(item.id),
        "PATCH",
        { name },
      );
      setItems((rows) =>
        rows.map((row) => (row.id === result.id ? result : row)),
      );
    } catch (e) {
      setError(messageOf(e));
    } finally {
      setBusy(false);
    }
  };
  const knownKey = /^[0-9a-f]{8}-[0-9a-f-]{27}$/i.test(selected);
  return (
    <Pane>
      <ListPane
        label={i18nT("Markings")}
        query={query}
        onQuery={setQuery}
        action={
          write && (
            <Button
              size="sm"
              variant="ghost"
              className="h-6 gap-1 px-1.5 text-xs"
              disabled={!project}
              onClick={() => setEditing("new")}
            >
              <IconPlus size={13} />
              {i18nT("New")}
            </Button>
          )
        }
      >
        <div className="mb-2 flex flex-col gap-1 px-1 pt-1">
          <Field label={i18nT("Project")}>
            <select
              aria-label={i18nT("Marking project")}
              className={fieldClass}
              value={project}
              onChange={(e) => setProject(e.target.value)}
            >
              {!projects.length && (
                <option value="">{i18nT("No projects")}</option>
              )}
              {projects.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name}
                </option>
              ))}
            </select>
          </Field>
          <PageControls
            offset={projectOffset}
            total={projectTotal}
            onChange={setProjectOffset}
          />
        </div>
        {read &&
          visible.map((item) => (
            <ListPaneItem
              key={item.id}
              selected={selected === item.id}
              onSelect={() => setSelected(item.id)}
              title={
                item.dimension_name
                  ? `${item.dimension_name}: ${item.name}`
                  : item.name
              }
              meta={
                item.sealed ? (
                  <Pill tone="warn">{i18nT("Sealed")}</Pill>
                ) : undefined
              }
            />
          ))}
        {read && items.length > 0 && visible.length === 0 && (
          <p className="px-2.5 py-2 text-xs text-muted-foreground">
            {i18nT("No markings match.")}
          </p>
        )}
        {read && (
          <PageControls offset={offset} total={total} onChange={setOffset} />
        )}
      </ListPane>
      <Detail>
        <ErrorNote>{error}</ErrorNote>
        {!project ? (
          <EmptyState
            title={i18nT("No project selected")}
            description={i18nT("Choose a project to see its markings.")}
          />
        ) : (
          <>
            <MyMarkingApprovals tenantId={tenantId} />
            {read && !selectedMarking && (
              <EmptyState
                title={i18nT("No markings yet")}
                description={i18nT(
                  "A marking labels sensitive records so only cleared people can see them.",
                )}
                action={
                  write && (
                    <Button size="sm" onClick={() => setEditing("new")}>
                      <IconPlus size={13} />
                      {i18nT("New marking")}
                    </Button>
                  )
                }
              />
            )}
            {read && selectedMarking && (
              <PageHeader
                title={
                  <InlineRename
                    value={selectedMarking.name}
                    label={i18nT("Marking name")}
                    disabled={!write || busy}
                    onSave={(next) => void rename(selectedMarking, next)}
                  />
                }
                meta={
                  <>
                    {selectedMarking.sealed && (
                      <Pill tone="warn">{i18nT("Sealed")}</Pill>
                    )}
                    <code className="text-caption text-muted-foreground">
                      {selectedMarking.value}
                    </code>
                    {selectedMarking.dimension_name && (
                      <Pill tone="warn">{selectedMarking.dimension_name}</Pill>
                    )}
                    {selectedMarking.category && (
                      <Pill>
                        {selectedMarking.category.replaceAll("_", " ")}
                      </Pill>
                    )}
                    {selectedMarking.version && (
                      <Pill>
                        {i18nT("Version {version}", {
                          version: selectedMarking.version,
                        })}
                      </Pill>
                    )}
                    {selectedMarking.propagates === false && (
                      <Pill>{i18nT("Does not extend to derived records")}</Pill>
                    )}
                  </>
                }
                description={
                  <>
                    <span className="block whitespace-pre-wrap">
                      {selectedMarking.description ||
                        i18nT(
                          "Records with this marking are hidden from anyone who is not cleared for it.",
                        )}
                    </span>
                    <span className="mt-1 block text-xs">
                      {selectedMarking.default_operations.length
                        ? i18nT("Requires clearance to {operations}.", {
                            operations: selectedMarking.default_operations
                              .map(operationName)
                              .join(" · "),
                          })
                        : i18nT("No content restrictions")}
                    </span>
                  </>
                }
                actions={
                  write && (
                    <>
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => setEditing(selectedMarking)}
                      >
                        <IconPencil size={13} />
                        {i18nT("Edit")}
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        className="text-muted-foreground hover:text-destructive"
                        disabled={busy}
                        onClick={() => void confirmRemove(selectedMarking)}
                      >
                        <IconTrash size={14} />
                        {i18nT("Delete")}
                      </Button>
                    </>
                  )
                }
              />
            )}
            {read && selectedMarking?.caller.may_grant && (
              <MarkingClearances
                key={`clearances:${selectedMarking.id}`}
                context={context}
                marking={selectedMarking}
              />
            )}
            {!read && appoint && (
              <Section title={i18nT("Marking")}>
                <Field
                  label={i18nT("Known marking reference")}
                  help={i18nT(
                    "Paste the reference you were given for this marking.",
                  )}
                >
                  <input
                    className={fieldClass}
                    value={selected}
                    onChange={(e) => setSelected(e.target.value)}
                  />
                </Field>
              </Section>
            )}
            {appoint && knownKey && (
              <MarkingAuthorities
                key={`authorities:${selected}`}
                context={context}
                keyId={selected}
              />
            )}
            {read &&
              selectedMarking &&
              (selectedMarking.caller.may_assign ||
                selectedMarking.caller.may_remove) && (
                <MarkingAssignments
                  key={`assignments:${selectedMarking.id}`}
                  context={context}
                  marking={selectedMarking}
                />
              )}
          </>
        )}
      </Detail>
      {editing && (
        <MarkingEditor
          context={context}
          marking={editing === "new" ? undefined : editing}
          onClose={() => setEditing(null)}
          onSaved={(item) => {
            setItems((rows) => [
              item,
              ...rows.filter((row) => row.id !== item.id),
            ]);
            setSelected(item.id);
            setRefresh((v) => v + 1);
          }}
        />
      )}
    </Pane>
  );
}
