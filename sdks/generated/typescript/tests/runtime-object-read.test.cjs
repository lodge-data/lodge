const assert = require('node:assert/strict');
const { test } = require('node:test');
const {
  RuntimeObjectReadFromJSON,
  RuntimeObjectReadToJSON,
  instanceOfRuntimeObjectRead,
} = require('../dist/models/RuntimeObjectRead.js');
const { RuntimeObjectReadStateVisibilityEnum } = require('../dist/index.js');

for (const state of [null, 'settled']) {
  test(`operational response preserves ${state === null ? 'withheld' : 'accessible'} state`, () => {
    const payload = {
      id: '22222222-2222-4222-8222-222222222222',
      canonical_name: 'Schedule',
      entity_type: 'schedule',
      entity_type_display_name: 'Schedule',
      created_at: '2026-10-24T12:00:00Z',
      updated_at: '2026-10-24T12:00:00Z',
      state,
      state_visibility: state === null ? 'withheld' : 'accessible',
      state_display_name: state === null ? 'Unavailable' : 'Settled',
      state_context: {},
    };
    const parsed = RuntimeObjectReadFromJSON(payload);
    assert.equal(instanceOfRuntimeObjectRead(parsed), true);
    assert.equal(parsed.state, state);
    assert.equal(parsed.stateVisibility, payload.state_visibility);
    assert.equal(
      parsed.stateVisibility,
      state === null
        ? RuntimeObjectReadStateVisibilityEnum.Withheld
        : RuntimeObjectReadStateVisibilityEnum.Accessible,
    );
    const encoded = RuntimeObjectReadToJSON(parsed);
    assert.equal(encoded.state, state);
    assert.equal(encoded.state_visibility, payload.state_visibility);
    assert.deepEqual(encoded.state_context, {});
  });
}
