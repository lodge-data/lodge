/**
 * Wires the ``control_network_workspace`` agent tool's command stream
 * into ``NetworkWorkspace``. Bundles one agent call into three
 * sequential concerns:
 *
 *   1. Workspace-wide short-circuits (``reset_all``, legacy
 *      ``graphs`` replacement, ``source=mapping`` replacement).
 *   2. Lifecycle action (``add_pane``/``close_pane``/``set_source``/
 *      ``set_active_pane``) — this resolves the "target pane" that
 *      any per-pane fields in the SAME call apply to. For
 *      ``add_pane`` that's the newly-created pane; for
 *      ``set_source`` that's the pane at ``pane_index``. Without
 *      an action, target defaults to ``pane_index`` or the active
 *      pane.
 *   3. Per-pane fields dispatched to the target via
 *      ``dispatchPerPane`` — which queues the command if the
 *      target's handle hasn't mounted yet (new pane is still
 *      waiting for its effect cycle).
 *
 * The single-target rule prevents the "agent adds pane 1 with
 * center=Jordan, but Jordan lands on pane 0 because the active
 * pane is still 0" class of bug.
 */

import type { MutableRefObject } from "react";
import { useEffect } from "react";
import { toast } from "sonner";
import { downloadLineageBundle } from "@/modules/lineage/lineageBundleDownload";
import type { NetworkSourceSelection } from "@/modules/network-analysis/DatasetSwitcher";
import { MAX_GRAPHS, UUID_RE } from "@/modules/network-analysis/graphsUrl";
import { type NetworkCommandResult } from "@/modules/network-analysis/paneHandle";
import type { WorkspaceCommandResult } from "../workspaceCommandTypes";
import {
  normaliseNetworkSituation,
  type NetworkSituation,
} from "./networkSituation";
import {
  hasPerPaneFields,
  normaliseSources,
  safeName,
} from "./NetworkWorkspace-snapshot";
import { defineSourceText, useI18n } from "@/lib/i18n";

interface UseNetworkWorkspaceCommandDispatchParams {
  commandRef?: MutableRefObject<
    | ((
        command: Record<string, unknown>,
      ) =>
        | Promise<void | WorkspaceCommandResult>
        | void
        | WorkspaceCommandResult)
    | null
  >;
  surfaceCommandRef: MutableRefObject<
    ((cmd: Record<string, unknown>) => void) | null
  >;
  commitGraphs: (next: NetworkSourceSelection[]) => void;
  dispatchPerPane: (
    index: number,
    cmd: Record<string, unknown>,
  ) => Promise<NetworkCommandResult>;
  clearPendingCommands: () => void;
  graphs: NetworkSourceSelection[];
  activePaneIndex: number;
  setActivePaneIndex: (index: number) => void;
  canPublish: boolean;
  publishDisabledReason: string | null;
  workspaceId: string | null;
  setPublishOpen: (open: boolean) => void;
  setCitationOpen: (open: boolean) => void;
  commitSituation: (situation: NetworkSituation | null) => void;
  setInvestigationOpen: (open: boolean) => void;
}

export function useNetworkWorkspaceCommandDispatch({
  commandRef,
  surfaceCommandRef,
  commitGraphs,
  dispatchPerPane,
  clearPendingCommands,
  graphs,
  activePaneIndex,
  setActivePaneIndex,
  canPublish,
  publishDisabledReason,
  workspaceId,
  setPublishOpen,
  setCitationOpen,
  commitSituation,
  setInvestigationOpen,
}: UseNetworkWorkspaceCommandDispatchParams) {
  const { t: i18nT } = useI18n();
  useEffect(() => {
    if (!commandRef) return;
    commandRef.current = async (cmd: Record<string, unknown>) => {
      // (1) Workspace-wide short-circuits.
      surfaceCommandRef.current?.(cmd);
      if ("situation" in cmd) {
        commitSituation(normaliseNetworkSituation(cmd.situation));
      }
      if (typeof cmd.open_investigation === "boolean") {
        setInvestigationOpen(cmd.open_investigation);
      }
      if (cmd.open_publish) {
        if (canPublish) {
          setPublishOpen(true);
        } else {
          toast.error(
            publishDisabledReason ?? i18nT("Cannot publish this workspace"),
          );
        }
      }
      if (cmd.open_citation_dialog) {
        if (workspaceId) {
          setCitationOpen(true);
        } else {
          toast.error(i18nT("Save this network workspace before citing it"));
        }
      }
      if (cmd.export_bundle) {
        if (workspaceId) {
          void downloadLineageBundle({
            kind: "network_workspace",
            id: workspaceId,
          });
        } else {
          toast.error(i18nT("Save this network workspace before exporting it"));
        }
      }
      if (cmd.reset_all) {
        commitGraphs([{ kind: "ontology" }]);
        return { ok: true, message: i18nT("Reset network workspace") };
      }
      const parsed = normaliseSources(cmd.graphs);
      if (parsed.length > 0) {
        commitGraphs(parsed);
        return { ok: true, message: i18nT("Updated network workspace graphs") };
      }
      if (
        cmd.source === "mapping" &&
        typeof cmd.mapping_id === "string" &&
        UUID_RE.test(cmd.mapping_id)
      ) {
        commitGraphs([
          {
            kind: "mapping",
            id: cmd.mapping_id,
            name: safeName(cmd.name),
          },
        ]);
        return { ok: true, message: i18nT("Opened mapping network") };
      }

      // (2) Lifecycle + target resolution.
      let targetIndex: number | null = null;
      if (cmd.action === "close_pane" && typeof cmd.pane_index === "number") {
        if (
          graphs.length > 1 &&
          cmd.pane_index >= 0 &&
          cmd.pane_index < graphs.length
        ) {
          commitGraphs(graphs.filter((_, i) => i !== cmd.pane_index));
          // Closing a pane shifts every higher pane's index down by
          // one. Any pending command still waiting for its original
          // target would fire on the WRONG pane post-close. Safer to
          // drop the whole queue than risk mis-routing — the agent
          // can re-send if it cared.
          clearPendingCommands();
        } else {
          toast.error(i18nT("Cannot close that network pane"));
        }
        // Close is terminal — per-pane fields after a close don't
        // target anything meaningful.
        return { ok: true };
      }
      if (cmd.action === "add_pane") {
        if (graphs.length < MAX_GRAPHS) {
          const parsedSrc = normaliseSources([cmd.source_spec]);
          const toAdd = parsedSrc[0] ?? { kind: "ontology" as const };
          targetIndex = graphs.length;
          commitGraphs([...graphs, toAdd]);
        } else {
          toast.error(
            i18nT("Network workspace can show at most {value0} panes", {
              value0: MAX_GRAPHS,
            }),
          );
        }
      } else if (
        cmd.action === "set_source" &&
        typeof cmd.pane_index === "number"
      ) {
        const parsedSrc = normaliseSources([cmd.source_spec]);
        if (
          parsedSrc.length > 0 &&
          cmd.pane_index >= 0 &&
          cmd.pane_index < graphs.length
        ) {
          targetIndex = cmd.pane_index;
          commitGraphs(
            graphs.map((g, i) => (i === cmd.pane_index ? parsedSrc[0] : g)),
          );
        } else {
          toast.error(i18nT("Cannot set that network pane source"));
        }
      } else if (
        cmd.action === "set_active_pane" &&
        typeof cmd.pane_index === "number"
      ) {
        if (cmd.pane_index >= 0 && cmd.pane_index < graphs.length) {
          setActivePaneIndex(cmd.pane_index);
          targetIndex = cmd.pane_index;
        } else {
          toast.error(i18nT("Cannot activate that network pane"));
        }
      } else if (typeof cmd.pane_index === "number") {
        if (cmd.pane_index >= 0 && cmd.pane_index < graphs.length) {
          targetIndex = cmd.pane_index;
        } else {
          toast.error(i18nT("Cannot target that network pane"));
        }
      } else if (graphs.length > 0) {
        targetIndex = Math.min(activePaneIndex, graphs.length - 1);
      }

      // (3) Per-pane dispatch — only if we have fields meant for a
      // pane AND a target. For ``add_pane`` / ``set_source`` the
      // target's handle isn't mounted yet; ``dispatchPerPane``
      // queues it.
      if (targetIndex !== null && hasPerPaneFields(cmd)) {
        return await dispatchPerPane(targetIndex, cmd);
      } else if (targetIndex === null && hasPerPaneFields(cmd)) {
        const message = defineSourceText("No network pane is available for that command");
        toast.error(message);
        return { ok: false, message };
      }
      return { ok: true };
    };
    return () => {
      if (commandRef) commandRef.current = null;
    };
  }, [commandRef, commitGraphs, dispatchPerPane, clearPendingCommands, graphs, activePaneIndex, canPublish, publishDisabledReason, workspaceId, surfaceCommandRef, setPublishOpen, setCitationOpen, commitSituation, setInvestigationOpen, setActivePaneIndex, i18nT]);
}
