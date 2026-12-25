import { useState } from "react";
import { IconTemplate } from "@tabler/icons-react";
import { apiFetch } from "@/api/client";
import { IconAction } from "@/components/ui/icon-action";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { Field, fieldClass } from "@/components/ui/field";
import { useIsSystemAdmin } from "@/hooks/useIsSystemAdmin";
import { usePolledFetch } from "@/hooks/usePolledFetch";
import { useProjectEntitlements } from "@/hooks/useProjectEntitlements";
import { useI18n } from "@/lib/i18n";
import { PublishAppTemplateDialog } from "./PublishAppTemplateDialog";
import { reviewAppTemplate } from "./api";

export function PublishAppTemplateAction({
  projectId,
  selectedId,
}: {
  projectId: string;
  selectedId?: string;
}) {
  const { t } = useI18n();
  const entitlements = useProjectEntitlements(projectId);
  const isSystemAdmin = useIsSystemAdmin();
  const [open, setOpen] = useState(false);
  const [appId, setAppId] = useState("");
  const apps = usePolledFetch(
    open ? projectId : null,
    (signal) =>
      apiFetch<{ id: string; name: string }[]>(
        `/app-workspaces?project_id=${encodeURIComponent(projectId)}`,
        { signal },
      ),
    null,
  );
  const [extra, setExtra] = useState<string[]>();
  const key = JSON.stringify([projectId, appId, extra]);
  const review = usePolledFetch(
    open && appId ? key : null,
    async (signal) => ({
      key,
      result: await reviewAppTemplate(projectId, appId, extra, signal),
    }),
    null,
  );
  const [initial, setInitial] = useState<typeof review.data>(null);
  function choose(id: string) {
    setAppId(id);
    setExtra(undefined);
    setInitial(null);
  }
  if (!entitlements.has("project.settings.write")) return null;
  const current = review.data?.key === key ? review.data : null;
  const form = initial ?? current;
  const app = apps.data?.find((a) => a.id === appId);
  const picker = (
    <Field label={t("App")}>
      <select
        className={fieldClass}
        value={appId}
        onChange={(e) => choose(e.target.value)}
      >
        <option value="">{t("Select an app")}</option>
        {apps.data?.map((a) => (
          <option key={a.id} value={a.id}>
            {a.name}
          </option>
        ))}
      </select>
    </Field>
  );
  return (
    <>
      <IconAction
        label={t("Publish as app template")}
        data-testid="publish-app-template"
        onClick={() => {
          choose(selectedId ?? "");
          setOpen(true);
        }}
      >
        <IconTemplate size={20} />
      </IconAction>
      {open &&
        (app && form ? (
          <PublishAppTemplateDialog
            key={appId}
            projectId={projectId}
            appName={app.name}
            publication={form.result.publication}
            appId={appId}
            picker={picker}
            review={current?.result}
            reviewError={review.error}
            onExtra={(ids) => {
              setInitial(form);
              setExtra(ids);
            }}
            onRefresh={review.reload}
            isSystemAdmin={isSystemAdmin}
            onClose={() => setOpen(false)}
            onChanged={() => setOpen(false)}
          />
        ) : (
          <Dialog open onOpenChange={setOpen}>
            <DialogContent>
              <DialogTitle>{t("Publish as app template")}</DialogTitle>
              {picker}
              {(apps.error || review.error) && (
                <div role="alert">
                  {apps.error || review.error}{" "}
                  <button
                    onClick={() => {
                      setExtra([]);
                      apps.reload();
                      review.reload();
                    }}
                  >
                    {t("Retry")}
                  </button>
                </div>
              )}
              {apps.data?.length === 0 && (
                <p>{t("No apps available in this project.")}</p>
              )}
              {app && !review.error && (
                <p role="status">{t("Loading dependencies…")}</p>
              )}
            </DialogContent>
          </Dialog>
        ))}
    </>
  );
}
