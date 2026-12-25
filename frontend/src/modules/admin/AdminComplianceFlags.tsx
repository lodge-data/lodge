import { IconRefresh, IconShieldLock } from "@tabler/icons-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import { ApiRequestError, apiFetch } from "@/api/client";
import { Separator } from "@/components/ui/separator";
import { useConfirm } from "@/providers/ConfirmProvider";
import {
  ComplianceProjectCard,
  ComplianceViewButton,
  ExportControlsEditor,
  IrbEditor,
  SummaryTile,
  editIrbState,
} from "./AdminComplianceFlagsComponents";
import {
  type ComplianceView,
  type EditState,
  type ExportControlsRow,
  type IrbEditState,
  type IrbMetadata,
  type ProjectRow,
  projectNeedsComplianceAction,
} from "./AdminComplianceFlagsTypes";
import { defineSourceText, useI18n, defineText } from "@/lib/i18n";

export function AdminComplianceFlags() {
  const { t: i18nT } = useI18n();
  const confirm = useConfirm();
  const [projects, setProjects] = useState<ProjectRow[]>([]);
  const [exportRows, setExportRows] = useState<
    Record<string, ExportControlsRow>
  >({});
  const [irbRows, setIrbRows] = useState<Record<string, IrbMetadata | null>>(
    {},
  );
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [view, setView] = useState<ComplianceView>("needs_action");
  const [edit, setEdit] = useState<EditState | null>(null);
  const [editIrb, setEditIrb] = useState<IrbEditState | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const projectRows = await apiFetch<ProjectRow[]>("/admin/projects");
      setProjects(projectRows);

      const exportEntries = await Promise.all(
        projectRows.map(async (project) => {
          try {
            const row = await apiFetch<ExportControlsRow>(
              `/admin/projects/${project.id}/export-controls`,
            );
            return [project.id, row] as const;
          } catch (err) {
            if (err instanceof ApiRequestError && err.status === 404) {
              return [
                project.id,
                {
                  project_id: project.id,
                  classification: null,
                  justification: null,
                  declared_by: null,
                  declared_at: null,
                } satisfies ExportControlsRow,
              ] as const;
            }
            throw err;
          }
        }),
      );
      setExportRows(Object.fromEntries(exportEntries));

      const irbEntries = await Promise.all(
        projectRows.map(async (project) => {
          try {
            const row = await apiFetch<IrbMetadata | null>(
              `/admin/projects/${project.id}/irb`,
            );
            return [project.id, row] as const;
          } catch (err) {
            if (err instanceof ApiRequestError && err.status === 404) {
              return [project.id, null] as const;
            }
            throw err;
          }
        }),
      );
      setIrbRows(Object.fromEntries(irbEntries));
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : defineSourceText("Failed to load compliance controls"),
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const rows = useMemo(
    () =>
      projects.map((project) => ({
        project,
        exportRow: exportRows[project.id],
        irb: irbRows[project.id] ?? null,
      })),
    [exportRows, irbRows, projects],
  );

  const needsActionRows = rows.filter(projectNeedsComplianceAction);
  const ferpaRows = rows.filter(({ project }) => project.ferpa_protected);
  const exportControlledRows = rows.filter(({ exportRow }) => {
    const classification = exportRow?.classification ?? null;
    return classification !== null && classification !== "none";
  });
  const irbRowsWithMetadata = rows.filter(({ irb }) => irb !== null);
  const visibleRows = rows.filter((row) => {
    if (view === "needs_action") return projectNeedsComplianceAction(row);
    if (view === "ferpa") return row.project.ferpa_protected;
    if (view === "export") {
      const classification = row.exportRow?.classification ?? null;
      return classification !== null && classification !== "none";
    }
    if (view === "irb") return row.irb !== null;
    return true;
  });

  const toggleFerpa = async (project: ProjectRow) => {
    const next = !project.ferpa_protected;
    const confirmed = await confirm(
      next
        ? {
            title: defineText('Mark "{value0}" as FERPA-protected?', {
              value0: project.name,
            }),
            description: i18nT(
              "Subsequent reads will emit FERPA disclosure events. This is a legal declaration and every flip is audit-logged.",
            ),
            confirmLabel: i18nT("Mark protected"),
            variant: "default",
          }
        : {
            title: defineText('Remove FERPA protection from "{value0}"?', {
              value0: project.name,
            }),
            description: i18nT(
              "Disclosure logging will stop on subsequent reads. Every flip is audit-logged.",
            ),
            confirmLabel: i18nT("Remove protection"),
          },
    );
    if (!confirmed) return;
    try {
      await apiFetch(`/admin/projects/${project.id}/ferpa`, {
        method: "PATCH",
        body: JSON.stringify({ ferpa_protected: next }),
      });
      toast.success(
        i18nT("FERPA {value0} on {value1}", {
          value0: next ? i18nT("enabled") : i18nT("disabled"),
          value1: project.name,
        }),
      );
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Update failed"));
    }
  };

  const submitExportControls = async () => {
    if (!edit) return;
    try {
      await apiFetch(`/admin/projects/${edit.projectId}/export-controls`, {
        method: "PUT",
        body: JSON.stringify({
          classification: edit.classification,
          justification: edit.justification.trim() || null,
        }),
      });
      toast.success(i18nT("Export-controls classification saved"));
      setEdit(null);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Update failed"));
    }
  };

  const submitIrb = async () => {
    if (!editIrb) return;
    const payload = Object.fromEntries(
      Object.entries(editIrb.metadata).filter(
        ([, value]) => value !== null && value !== "",
      ),
    );
    try {
      await apiFetch(`/admin/projects/${editIrb.projectId}/irb`, {
        method: "PUT",
        body: JSON.stringify(payload),
      });
      toast.success(i18nT("IRB metadata saved"));
      setEditIrb(null);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Update failed"));
    }
  };

  const clearIrb = async (project: ProjectRow) => {
    const confirmed = await confirm({
      title: defineText('Clear IRB metadata on "{value0}"?', {
        value0: project.name,
      }),
      description: i18nT(
        "This removes the protocol record. Clearing metadata does not retroactively unregulate already-collected data.",
      ),
      confirmLabel: i18nT("Clear metadata"),
    });
    if (!confirmed) return;
    try {
      await apiFetch(`/admin/projects/${project.id}/irb`, { method: "DELETE" });
      toast.success(i18nT("IRB metadata cleared"));
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Update failed"));
    }
  };

  const clearExportControls = async (project: ProjectRow) => {
    const confirmed = await confirm({
      title: defineText('Clear export-controls classification on "{value0}"?', {
        value0: project.name,
      }),
      description: i18nT(
        "This reverts the project to the unrestricted default. It does not retroactively declassify already-collected data.",
      ),
      confirmLabel: i18nT("Clear classification"),
    });
    if (!confirmed) return;
    try {
      await apiFetch(`/admin/projects/${project.id}/export-controls`, {
        method: "DELETE",
      });
      toast.success(i18nT("Classification cleared"));
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Update failed"));
    }
  };

  const answer =
    needsActionRows.length > 0
      ? `${needsActionRows.length} projects need compliance review`
      : "Project compliance controls are current";

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between px-2 pb-2 pt-2">
        <div className="flex items-center gap-3">
          <IconShieldLock className="h-5 w-5 text-muted-foreground" />
          <h1 className="text-lg font-semibold text-foreground">
            {i18nT("Project Compliance Controls")}
          </h1>
        </div>
        <button
          type="button"
          onClick={load}
          disabled={loading}
          className="flex items-center gap-1 rounded border border-border px-2 py-1 text-xs hover:bg-surface-hover disabled:opacity-50"
        >
          <IconRefresh size={12} className={loading ? "animate-spin" : ""} />
          {i18nT("Refresh")}
        </button>
      </div>
      <Separator />

      <div className="space-y-3 border-b border-border bg-muted/20 px-3 py-3">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <div className="text-caption text-muted-foreground">
              {i18nT("Compliance answer")}
            </div>
            <div className="mt-1 text-lg font-semibold">{answer}</div>
            <p className="mt-1 max-w-3xl text-xs text-muted-foreground">
              {i18nT(
                "FERPA enables disclosure logging, export classifications gate reads to certified users, and IRB metadata blocks regulated reads when a protocol is pending, expired, or incomplete.",
              )}
            </p>
          </div>
          <div className="grid min-w-[360px] grid-cols-4 gap-2">
            <SummaryTile
              label={defineSourceText("Needs review")}
              value={needsActionRows.length}
              tone={needsActionRows.length ? "warn" : "good"}
            />
            <SummaryTile label={defineSourceText("FERPA")} value={ferpaRows.length} />
            <SummaryTile label={defineSourceText("Export")} value={exportControlledRows.length} />
            <SummaryTile label={defineSourceText("IRB")} value={irbRowsWithMetadata.length} />
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          <ComplianceViewButton
            view="needs_action"
            active={view}
            count={needsActionRows.length}
            onClick={setView}
          >
            {i18nT("Needs action")}
          </ComplianceViewButton>
          <ComplianceViewButton
            view="ferpa"
            active={view}
            count={ferpaRows.length}
            onClick={setView}
          >
            {i18nT("FERPA")}
          </ComplianceViewButton>
          <ComplianceViewButton
            view="export"
            active={view}
            count={exportControlledRows.length}
            onClick={setView}
          >
            {i18nT("Export controls")}
          </ComplianceViewButton>
          <ComplianceViewButton
            view="irb"
            active={view}
            count={irbRowsWithMetadata.length}
            onClick={setView}
          >
            {i18nT("IRB / ethics")}
          </ComplianceViewButton>
          <ComplianceViewButton
            view="all"
            active={view}
            count={projects.length}
            onClick={setView}
          >
            {i18nT("All projects")}
          </ComplianceViewButton>
        </div>
      </div>

      {error ? (
        <div className="m-3 rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
          {error}
        </div>
      ) : null}

      {edit ? (
        <ExportControlsEditor
          edit={edit}
          setEdit={setEdit}
          onCancel={() => setEdit(null)}
          onSave={submitExportControls}
        />
      ) : null}

      {editIrb ? (
        <IrbEditor
          editIrb={editIrb}
          setEditIrb={setEditIrb}
          onCancel={() => setEditIrb(null)}
          onSave={submitIrb}
        />
      ) : null}

      <div className="flex-1 overflow-auto p-3">
        {projects.length === 0 && !loading ? (
          <div className="rounded border border-dashed border-border p-6 text-center text-sm text-muted-foreground">
            {i18nT("No projects found.")}
          </div>
        ) : null}
        {projects.length > 0 && visibleRows.length === 0 ? (
          <div className="rounded border border-dashed border-border p-6 text-center text-sm text-muted-foreground">
            {i18nT("No projects match this view.")}
          </div>
        ) : null}
        <div className="grid gap-3">
          {visibleRows.map(({ project, exportRow, irb }) => (
            <ComplianceProjectCard
              key={project.id}
              project={project}
              exportRow={exportRow}
              irb={irb}
              onToggleFerpa={toggleFerpa}
              onEditExport={(nextProject, row) =>
                setEdit({
                  projectId: nextProject.id,
                  classification: row?.classification ?? "EAR",
                  justification: row?.justification ?? "",
                })
              }
              onClearExport={clearExportControls}
              onEditIrb={(nextProject, row) =>
                setEditIrb(editIrbState(nextProject, row))
              }
              onClearIrb={clearIrb}
            />
          ))}
        </div>
      </div>
    </div>
  );
}
