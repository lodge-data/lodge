import {
  useCallback,
  useEffect,
  useEffectEvent,
  useRef,
  useState,
} from "react";
import {
  getTabularDataTable,
  listTabularOntologyMappings,
  type TabularDataTableSummary,
  type TabularOntologyMapping,
} from "./api";
import { defineSourceText } from "@/lib/i18n";
import { isMappingReadPermissionDenied } from "./mappingStatusModel";

/** Mapping status must never wait for editor metadata or relationship targets. */
export function useTabularMappingContext(
  projectId: string,
  datatableId: string,
  editing: boolean,
  onReloaded?: (mappings: TabularOntologyMapping[]) => void,
) {
  const identity = JSON.stringify([projectId, datatableId]);
  const notify = useEffectEvent((rows: TabularOntologyMapping[]) =>
    onReloaded?.(rows),
  );
  const request = useRef<AbortController | null>(null);
  const [state, setState] = useState<{
    identity: string;
    mappings: TabularOntologyMapping[];
    loading: boolean;
    unknown: boolean;
    error: string | null;
  }>({ identity, mappings: [], loading: true, unknown: false, error: null });
  const [table, setTable] = useState<{
    identity: string;
    value: TabularDataTableSummary | null;
    error: string | null;
  }>();
  const [targets, setTargets] = useState<{
    identity: string;
    rows: TabularOntologyMapping[];
    error: string | null;
  }>();
  const [contextRetry, setContextRetry] = useState(0);
  const reloadMappings = useCallback(async () => {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setState({
      identity,
      mappings: [],
      loading: true,
      unknown: false,
      error: null,
    });
    try {
      const rows = await listTabularOntologyMappings(
        projectId,
        datatableId,
        true,
        controller.signal,
      );
      if (controller.signal.aborted) return;
      setState({
        identity,
        mappings: rows,
        loading: false,
        unknown: false,
        error: null,
      });
    } catch (cause) {
      if (controller.signal.aborted) return;
      const unknown = isMappingReadPermissionDenied(cause);
      setState({
        identity,
        mappings: [],
        loading: false,
        unknown,
        error: unknown
          ? null
          : cause instanceof Error
            ? cause.message
            : defineSourceText("Failed to load mappings"),
      });
    }
  }, [identity, projectId, datatableId]);
  useEffect(() => {
    if (
      state.identity === identity &&
      !state.loading &&
      !state.unknown &&
      !state.error
    )
      notify(state.mappings);
  }, [state, identity]);
  useEffect(() => {
    void reloadMappings();
    return () => request.current?.abort();
  }, [reloadMappings]);
  useEffect(() => {
    const controller = new AbortController();
    void getTabularDataTable(datatableId, controller.signal)
      .then((value) => {
        if (!controller.signal.aborted)
          setTable({ identity, value, error: null });
      })
      .catch((cause: unknown) => {
        if (!controller.signal.aborted)
          setTable({
            identity,
            value: null,
            error:
              cause instanceof Error
                ? cause.message
                : defineSourceText("Failed to load table columns"),
          });
      });
    return () => controller.abort();
  }, [identity, datatableId, contextRetry]);
  useEffect(() => {
    if (!editing) return;
    const controller = new AbortController();
    void listTabularOntologyMappings(
      projectId,
      undefined,
      false,
      controller.signal,
    )
      .then((rows) => {
        if (!controller.signal.aborted)
          setTargets({ identity, rows, error: null });
      })
      .catch((cause: unknown) => {
        if (!controller.signal.aborted)
          setTargets({
            identity,
            rows: [],
            error:
              cause instanceof Error
                ? cause.message
                : defineSourceText("Failed to load relationship targets"),
          });
      });
    return () => controller.abort();
  }, [identity, projectId, editing, contextRetry]);
  const current =
    state.identity === identity
      ? state
      : { mappings: [], loading: true, unknown: false, error: null };
  const selectedTable = table?.identity === identity ? table.value : null;
  const contextError =
    (table?.identity === identity ? table.error : null) ??
    (editing && targets?.identity === identity ? targets.error : null);
  return {
    loadedMappings: current.mappings,
    loading: current.loading,
    mappingStatusUnknown: current.unknown,
    mappingError: current.error,
    selectedTable,
    contextError,
    contextLoading: !selectedTable && !contextError,
    projectMappings: targets?.identity === identity ? targets.rows : [],
    targetsLoading: editing && targets?.identity !== identity,
    reloadMappings,
    retryContext: () => {
      setTable(undefined);
      setTargets(undefined);
      setContextRetry((value) => value + 1);
    },
  };
}
