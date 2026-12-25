const assert = require('node:assert/strict');
const { test } = require('node:test');
const { createRequire } = require('node:module');
const root = process.cwd();
const parent = root.endsWith('/docs-site') ? 'gray-matter' : 'texture-compressor';
const caller = createRequire(require.resolve(`${parent}/package.json`, { paths: [root] }));
const owner = parent === 'gray-matter' ? createRequire(caller.resolve('js-yaml/package.json')) : caller;
const argparse = createRequire(owner.resolve('argparse/package.json'));
const { sprintf } = argparse('sprintf-js');

test('actual argparse caller uses the bounded numeric formatter', () => {
  assert.equal(argparse('sprintf-js/package.json').version, '1.0.3-lodge.1');
  for (const digits of ['101', '1000000000', '9'.repeat(400)]) {
    for (const type of ['f', 'e', 'g']) {
      const result = sprintf(`%.${digits}${type}`, 1.25);
      assert.equal(typeof result, 'string');
      assert.ok(result.length <= 107);
    }
  }
  assert.equal(sprintf('%.0g', 1.25), '1');
  assert.equal(sprintf('%.2f %.3g %.2e', 1.25, 1.25, 1.25), '1.25 1.25 1.25e+0');
  assert.equal(sprintf('%(name)s', { name: 'file' }), 'file');
  assert.equal(sprintf('%04d', 3), '0003');
});

test('YAML and argparse still process ordinary inputs and help', () => {
  const Parser = owner('argparse').ArgumentParser;
  const parser = new Parser({ prog: 'security-check', addHelp: true });
  parser.addArgument(['--count'], { type: 'int', defaultValue: 2 });
  assert.equal(parser.parseArgs(['--count', '3']).count, 3);
  assert.match(parser.formatHelp(), /--count COUNT/);
  if (parent === 'gray-matter') {
    assert.deepEqual(require(caller.resolve('gray-matter'))('---\ntitle: Example\ncount: 3\n---\nBody').data, { title: 'Example', count: 3 });
  }
});
