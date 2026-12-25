'use strict';

const fields = require('./fields');
const { fetchEntityPage } = require('./records');

const POLL_LIMIT = 100;

const fetchRecent = (z, bundle, orderBy) =>
  fetchEntityPage(z, {
    project_id: bundle.inputData.project_id,
    entity_type: bundle.inputData.entity_type,
    order_by: orderBy,
    view: 'full',
    limit: POLL_LIMIT,
  });

const inputFields = [fields.project, fields.entityType({ required: false, writable: false })];

module.exports = { fetchRecent, inputFields };
