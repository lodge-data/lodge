'use strict';

const project = {
  key: 'project_id',
  label: 'Project',
  required: true,
  dynamic: 'projectList.id.name',
  altersDynamicFields: true,
  helpText: 'The Lodge project that holds the records.',
};

const entityType = ({ required, writable }) => ({
  key: 'entity_type',
  label: 'Record Type',
  required,
  dynamic: writable ? 'writableEntityTypeList.id.name' : 'entityTypeList.id.name',
  altersDynamicFields: true,
  helpText: required
    ? 'The kind of record, such as Customer, Part or Work Order.'
    : 'The kind of record, such as Customer, Part or Work Order. Leave blank for every type.',
});

const record = {
  key: 'entity_id',
  label: 'Record',
  required: true,
  dynamic: 'recordList.id.name',
  search: 'findRecord.entity_id',
  helpText: 'The record to change. Choose one, or map the Entity Id from an earlier step.',
};

const otherProperties = {
  key: 'other_properties',
  label: 'Other Properties',
  dict: true,
  required: false,
  helpText:
    'Property names and values not listed above. Each name must be a property the record type declares.',
};

const effectiveDate = {
  key: 'effective_date',
  label: 'Effective Date',
  type: 'datetime',
  required: false,
  helpText:
    'When the new values took effect. Required when you set a property that Lodge keeps the history of.',
};

module.exports = { effectiveDate, entityType, otherProperties, project, record };
