import React from "react";
import { createRoot } from "react-dom/client";
import { SourceContractDialog } from "@/modules/ontology-studio/SourceContractDialog";
import { ConfirmProvider } from "@/providers/ConfirmProvider";
import { setApiFetchTransport } from "@/api/client";
import "@/index.css";
import { FieldRow } from "@/modules/ontology-studio/ui";
import { InspectorKV } from "@/modules/pipelines/inspectors/Inspector";

    const entities = Array.from({ length: 40 }, (_, i) => ({ id: `type-${i}`, name: `type_${i}`, display_name: `Type ${i}` }));
    entities.push({ id: 'retired', name: 'retired', display_name: 'Retired', deprecated_at: '2026-01-01' });
    const relationships = [{ id: 'related', name: 'related_to', display_name: 'Related to', inference_enabled: true, from_entity_type: '*' },
      { id: 'member', name: 'member_of', display_name: 'Member of' }];
    const state = window.contractTest = { reads: 0, writes: [], open: true, projectId: 'project-one', sourceId: 'source-one', sourceKind: 'document', tick: 0 };
    const readinessCase = new URLSearchParams(location.search).get('readiness');
    state.incomplete = readinessCase === 'incomplete';
    state.readinessError = false;
    state.policyMetadata = state.incomplete ? { ontology_contract_mode: 'entities_only', entity_type_scope: 'selected', allowed_entity_types: ['type_0', 'type_1', 'type_2', 'type_3'] } : { ontology_contract_mode: 'entities_only' };
    setApiFetchTransport(async (path, init) => {
      if (path.startsWith('/admin/entity-types?')) { state.reads++; return Response.json(entities); }
      if (path.startsWith('/admin/relationship-types?')) return Response.json(relationships);
      if (path.startsWith('/admin/entity-resolution-contracts?')) return Response.json((state.incomplete ? entities.slice(0, 1) : [...entities, {name:'*'}]).map(type => ({entity_type_name:type.name, enabled:true, version:1})));
      if (path.startsWith('/admin/ontology/completeness?')) {
        if (state.readinessError) throw Error('Readiness temporarily unavailable');
        return Response.json({assets:[{asset_id:state.sourceId, asset_kind:state.sourceKind,
          contract_status:state.incomplete?'contract_incomplete':'ready',
          contract_reason:state.incomplete?'No entity resolution contract is configured for type_1.':'Ontology contract is complete.',
          missing_contract_items:state.incomplete?['type_1','type_2','type_3'].map(name=>`entity_resolution:${name}`):[],
        }]});
      }
      if (path.startsWith('/admin/ontology/projection-policies')) {
        if (init.method && init.method !== 'GET') {
          const payload = JSON.parse(init.body);
          state.writes.push(payload);
          return Response.json({ id: 'policy', ...payload });
        }
        return Response.json({ policies: [{ id: 'policy', enabled: true, metadata_json: state.policyMetadata }] });
      }
      throw new Error(`Unexpected fixture API: ${path}`);
    });
    function Harness() {
      const [, setTick] = React.useState(0);
      state.refresh = () => setTick(tick => tick + 1);
      state.tick++;
      return React.createElement(ConfirmProvider, null, React.createElement(SourceContractDialog, {
        projectId: state.projectId,
        target: state.open ? {
          asset_id: state.sourceId, asset_kind: state.sourceKind, name: 'Fixture source',
          contract_mode: state.policyMetadata.ontology_contract_mode,
          contract_policy: {
            policy_id: 'policy', inherited: false,
            entity_type_scope: state.policyMetadata.entity_type_scope === 'unbounded' ? 'unbounded' : 'selected',
            relationship_type_scope: 'selected',
            allowed_entity_types: state.policyMetadata.allowed_entity_types ?? [],
            allowed_relationship_types: [],
            tabular_entity_projection_mode: 'mapping',
          },
        } : null,
        onClose: () => { state.open = false; state.refresh(); },
        onSaved: () => { state.saved = true; },
        onConfigureMatching: name => { state.matchingTarget = name; },
      }));
    }
    state.root = createRoot(document.getElementById('test-root'));
    state.root.render(React.createElement(Harness));

state.showLayout = (width) => {
  state.root.render(React.createElement("div", { style: { width }, "data-layout": true },
    React.createElement(FieldRow, { label: "VeryLongUnbrokenOntologyTypeName".repeat(4) }, "Identifier match"),
    React.createElement(InspectorKV, { rows: [["LongUnbrokenInspectorLabel".repeat(4), "Identifier match and another long resolution description"]] }),
    React.createElement("dl", { className: "grid grid-cols-[6rem_1fr] gap-3" },
      React.createElement("dt", null, "UnbrokenTranslatedLabel".repeat(4)),
      React.createElement("dd", null, "UnbrokenTranslatedValue".repeat(4))),
  ));
};
