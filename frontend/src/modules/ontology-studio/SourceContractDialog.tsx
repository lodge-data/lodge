import { useEffect, useEffectEvent, useRef, useState } from "react";
import { toast } from "sonner";

import { apiFetch } from "@/api/client";
import { useConfirm } from "@/providers/ConfirmProvider";
import { ensureGlobalRelationshipProjector } from "@/modules/admin/ontologyCompleteness/contractApi";
import { DEFAULT_CONTRACT_DRAFT } from "@/modules/admin/ontologyCompleteness/helpers";
import type {
  CompletenessAsset,
  ContractDraft,
  ContractMode,
  CompletenessResponse,
} from "@/modules/admin/ontologyCompleteness/types";
import {
  createOntologyProjectionPolicy,
  listOntologyProjectionPolicies,
  updateOntologyProjectionPolicy,
} from "@/modules/pipelines/api";
import {
  listRelationshipTypes,
  type EntityTypeDefinitionRead,
  type RelationshipTypeRead,
} from "@/modules/pipelines/connectorAdminApi";
import { SourceContractWalkthrough } from "./SourceContractWalkthrough";
import {
  listResolutionContracts,
  type ResolutionContract,
} from "./resolutionWorkbenchApi";

export function SourceContractDialog({
  projectId,
  target,
  onClose,
  onSaved,
  onConfigureMatching,
}: {
  projectId: string;
  target: CompletenessAsset | null;
  onClose: () => void;
  onSaved: () => void;
  onConfigureMatching?: (entityType: string) => void;
}) {
  const confirm = useConfirm();
  const [draft, setDraft] = useState<ContractDraft>(DEFAULT_CONTRACT_DRAFT);
  const [entityTypes, setEntityTypes] = useState<EntityTypeDefinitionRead[]>(
    [],
  );
  const [relationshipTypes, setRelationshipTypes] = useState<
    RelationshipTypeRead[]
  >([]);
  const [readyTargetKey, setReadyTargetKey] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [resolutionContracts, setResolutionContracts] = useState<
    ResolutionContract[]
  >([]);
  const [savedValidation, setSavedValidation] =
    useState<CompletenessAsset | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const session = useRef<AbortController | null>(null);

  const sourceAssetId = target?.asset_id;
  const sourceAssetKind = target?.asset_kind;
  const targetKey =
    sourceAssetId && sourceAssetKind
      ? JSON.stringify([projectId, sourceAssetKind, sourceAssetId])
      : null;
  const closeAfterLoadError = useEffectEvent(() => onClose());
  // Read at load time only, so a background completeness refresh never
  // resets a draft the person is editing.
  const readEffectiveDraft = useEffectEvent(() =>
    target ? draftFromEffectiveContract(target) : DEFAULT_CONTRACT_DRAFT,
  );

  useEffect(() => {
    if (!sourceAssetId || !sourceAssetKind) {
      setReadyTargetKey(null);
      return;
    }
    const controller = new AbortController();
    session.current = controller;
    setReadyTargetKey(null);
    setSaving(false);
    setSavedValidation(null);
    setSaveError(null);
    void (async () => {
      try {
        const [entityRows, relationshipRows, contracts] = await Promise.all([
          apiFetch<EntityTypeDefinitionRead[]>(
            `/admin/entity-types?project_id=${projectId}&include_deprecated=false`,
            { signal: controller.signal },
          ),
          listRelationshipTypes({ projectId }),
          listResolutionContracts(projectId, undefined, controller.signal),
        ]);
        if (controller.signal.aborted) return;
        setDraft(readEffectiveDraft());
        setEntityTypes(entityRows);
        setRelationshipTypes(relationshipRows);
        setResolutionContracts(contracts);
        setReadyTargetKey(targetKey);
      } catch (cause) {
        if (!controller.signal.aborted) {
          toast.error(
            cause instanceof Error
              ? cause.message
              : "Failed to load the extraction contract",
          );
          closeAfterLoadError();
        }
      }
    })();
    return () => {
      controller.abort();
      if (session.current === controller) session.current = null;
    };
  }, [projectId, sourceAssetId, sourceAssetKind, targetKey]);

  async function save(nextDraft: ContractDraft, configureType?: string) {
    const controller = session.current;
    if (!target || !controller || controller.signal.aborted) return;
    if (nextDraft.mode === "disabled") {
      const approved = await confirm({
        title: "Disable ontology for this source?",
        description:
          "This source will stop producing ontology entities and relationships until the contract is re-enabled.",
        confirmLabel: "Disable",
      });
      if (!approved) return;
    }
    if (
      nextDraft.mode !== "disabled" &&
      ((nextDraft.entityTypeScope !== "unbounded" &&
        nextDraft.allowedEntityTypes.length === 0) ||
        (nextDraft.mode === "entities_and_relationships" &&
          nextDraft.relationshipTypeScope !== "unbounded" &&
          nextDraft.allowedRelationshipTypes.length === 0))
    ) {
      toast.error(
        "Select allowed types or explicitly choose unbounded extraction.",
      );
      return;
    }
    if (controller.signal.aborted) return;
    setSaving(true);
    setSaveError(null);
    let persisted = false;
    try {
      const targetAssetKey =
        target.asset_kind === "document" ? "entities" : "tabular_ontology";
      const payload = {
        project_id: projectId,
        source_asset_kind: target.asset_kind,
        source_asset_id: target.asset_id,
        target_asset_key: targetAssetKey,
        enabled: nextDraft.mode !== "disabled",
        mode:
          nextDraft.mode === "disabled"
            ? "disabled"
            : target.asset_kind === "document"
              ? "immediate"
              : "terminal_only",
        metadata_json: {
          ontology_contract_mode: nextDraft.mode,
          configured_from: "ontology_extraction_workbench",
          entity_type_scope: nextDraft.entityTypeScope ?? "selected",
          relationship_type_scope:
            nextDraft.relationshipTypeScope ?? "selected",
          allowed_entity_types:
            nextDraft.entityTypeScope === "unbounded"
              ? []
              : nextDraft.allowedEntityTypes,
          allowed_relationship_types:
            nextDraft.relationshipTypeScope === "unbounded"
              ? []
              : nextDraft.allowedRelationshipTypes,
          ...(target.asset_kind === "datatable" &&
          nextDraft.mode !== "disabled" &&
          nextDraft.entityProjectionMode === "agent_rows"
            ? {
                tabular_entity_projection_mode: "agent_rows",
                agent_entity_types:
                  nextDraft.entityTypeScope === "unbounded"
                    ? ["*"]
                    : nextDraft.allowedEntityTypes,
              }
            : {}),
        },
      };
      const existing = await listOntologyProjectionPolicies({
        projectId,
        sourceAssetKind: target.asset_kind,
        sourceAssetId: target.asset_id,
        targetAssetKey,
        limit: 1,
      });
      const policy = existing.policies.at(0);
      if (controller.signal.aborted) return;
      if (policy?.id) await updateOntologyProjectionPolicy(policy.id, payload);
      else await createOntologyProjectionPolicy(payload);
      persisted = true;
      if (controller.signal.aborted) return;
      if (nextDraft.mode === "entities_and_relationships") {
        await ensureGlobalRelationshipProjector(projectId);
      }
      if (controller.signal.aborted) return;
      const response = await apiFetch<CompletenessResponse>(
        `/admin/ontology/completeness?project_id=${projectId}`,
        { signal: controller.signal },
      );
      if (controller.signal.aborted) return;
      const validated = response.assets.find(
        (asset) =>
          asset.asset_kind === target.asset_kind &&
          asset.asset_id === target.asset_id,
      );
      if (!validated)
        throw new Error(
          "The saved source was not returned by the readiness check.",
        );
      setSavedValidation(validated);
      onSaved();
      if (
        configureType &&
        validated.missing_contract_items.includes(
          `entity_resolution:${configureType}`,
        ) &&
        onConfigureMatching
      ) {
        onClose();
        onConfigureMatching(configureType);
      } else if (
        validated.contract_status === "ready" ||
        validated.contract_status === "disabled"
      ) {
        toast.success(
          validated.contract_status === "disabled"
            ? "Extraction disabled"
            : "Extraction contract ready",
        );
        onClose();
      } else {
        toast.warning("Extraction settings saved; setup is still incomplete");
      }
    } catch (cause) {
      if (controller.signal.aborted) return;
      const message =
        cause instanceof Error ? cause.message : "Failed to save the contract";
      setSaveError(
        persisted
          ? `Settings were saved, but readiness could not be confirmed: ${message}`
          : message,
      );
      if (persisted) onSaved();
    } finally {
      if (!controller.signal.aborted) setSaving(false);
    }
  }

  return target && readyTargetKey === targetKey ? (
    <SourceContractWalkthrough
      key={targetKey}
      open
      sourceName={target.name}
      sourceKind={target.asset_kind}
      source={target}
      inheritedContract={target.contract_policy.inherited}
      draft={draft}
      entityTypes={entityTypes}
      relationshipTypes={relationshipTypes}
      busy={saving}
      resolutionContracts={resolutionContracts}
      savedValidation={savedValidation}
      saveError={saveError}
      onDraftChange={() => {
        setSavedValidation(null);
        setSaveError(null);
      }}
      onConfigureMatching={
        onConfigureMatching
          ? (nextDraft, type) => void save(nextDraft, type)
          : undefined
      }
      onOpenChange={(open) => !open && onClose()}
      onSave={(nextDraft) => void save(nextDraft)}
    />
  ) : null;
}

function isContractMode(value: unknown): value is ContractMode {
  return (
    value === "disabled" ||
    value === "entities_only" ||
    value === "entities_and_relationships"
  );
}

// The completeness check compiles the contract the backend actually runs and
// names the policy row that governs it (the asset's own, or an inherited
// project- or tenant-wide one), so the editor opens on exactly that contract.
function draftFromEffectiveContract(target: CompletenessAsset): ContractDraft {
  const policy = target.contract_policy;
  return {
    ...DEFAULT_CONTRACT_DRAFT,
    mode: isContractMode(target.contract_mode)
      ? target.contract_mode
      : DEFAULT_CONTRACT_DRAFT.mode,
    entityProjectionMode: policy.tabular_entity_projection_mode,
    entityTypeScope: policy.entity_type_scope,
    relationshipTypeScope: policy.relationship_type_scope,
    allowedEntityTypes: policy.allowed_entity_types,
    allowedRelationshipTypes: policy.allowed_relationship_types,
  };
}
