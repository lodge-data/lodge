const assert = require('node:assert/strict');
const { test } = require('node:test');
const operations = require('../dist/models/ChangeSetDraftOperationsInner.js');

test('access change input approvals round-trip through the generated union', () => {
  const ruleId = 'a0000132-0000-4000-a000-000000000132';
  for (const wire of [
    { op: 'approve_rule_inputs', rule_id: ruleId },
    { op: 'revoke_rule_inputs', rule_id: ruleId, approval_ids: ['a0000113-0000-4000-8000-000000000113'] },
  ]) {
    const decoded = operations.ChangeSetDraftOperationsInnerFromJSON(wire);
    assert.deepEqual(operations.ChangeSetDraftOperationsInnerToJSON(decoded), wire);
  }
});
