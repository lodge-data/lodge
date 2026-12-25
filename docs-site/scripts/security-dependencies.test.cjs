const assert = require('node:assert/strict');
const { test } = require('node:test');
const http = require('node:http');
const { createRequire } = require('node:module');
const sockjs = require('sockjs');
const dependency = createRequire(require.resolve('sockjs/package.json'));

test('SockJS still establishes sessions with the patched UUID dependency', async () => {
  const server = http.createServer();
  const socket = sockjs.createServer({ log() {} });
  let connectionId;
  socket.on('connection', (connection) => {
    connectionId = connection.id;
    connection.close();
  });
  socket.installHandlers(server, { prefix: '/socket' });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  try {
    const response = await fetch(`http://127.0.0.1:${server.address().port}/socket/000/test/xhr`, { method: 'POST', signal: AbortSignal.timeout(5000) });
    assert.equal(response.status, 200);
    assert.match(await response.text(), /^o\n/);
    assert.equal(dependency('uuid').validate(connectionId), true);
    assert.throws(() => dependency('uuid').v5('x', dependency('uuid').v5.DNS, new Uint8Array(8), 4), RangeError);
  } finally {
    server.closeAllConnections();
    await new Promise(resolve => server.close(resolve));
  }
});

const globDependency = createRequire(require.resolve('micromatch/package.json'));
const cacheDependency = createRequire(require.resolve('cacheable-request'));

test('the glob dependency rejects recursive nesting and preserves normal patterns', () => {
  const braces = globDependency('braces');
  for (const pair of [['{', '}'], ['(', ')']]) {
    const pattern = pair[0].repeat(4000) + 'a,b' + pair[1].repeat(4000);
    assert.throws(() => braces(pattern), { name: 'SyntaxError', message: /nesting exceeds/ });
  }
  assert.deepEqual(braces.expand('src/{a,{b,c}}/{1..2}.js'), [
    'src/a/1.js', 'src/a/2.js', 'src/b/1.js', 'src/b/2.js', 'src/c/1.js', 'src/c/2.js',
  ]);
  assert.deepEqual(require('micromatch')(['a.js', 'b.ts', 'c.py'], '*.{js,ts}'), ['a.js', 'b.ts']);
});

test('max-stale cannot override shared-cache confidentiality or mandatory revalidation', () => {
  const Policy = cacheDependency('http-cache-semantics');
  const original = { url: 'https://example.invalid/a', method: 'GET', headers: {} };
  const request = { ...original, headers: { 'cache-control': 'max-stale' } };
  for (const headers of [
    { 'set-cookie': 'session=private', 'cache-control': 'max-age=100' },
    { 'cache-control': 'proxy-revalidate, max-age=100' },
    { 'cache-control': 'no-cache, max-age=100' },
    { 'cache-control': 'private, max-age=100' },
    { 'cache-control': 'no-store, max-age=100' },
    { 'set-cookie': 'session=private', 'cache-control': 'max-age=100, stale-while-revalidate=1000, stale-if-error=1000' },
  ]) {
    const policy = new Policy(original, { status: 200, headers }, { shared: true });
    for (const candidate of [policy, Policy.fromObject(policy.toObject())]) {
      assert.equal(candidate.satisfiesWithoutRevalidation(request), false, JSON.stringify(headers));
      assert.equal(candidate.evaluateRequest(request).response, undefined);
      assert.equal(candidate.useStaleWhileRevalidate(), false);
      assert.equal(candidate._useStaleIfError(), false);
    }
  }
  const ordinary = new Policy(original, { status: 200, headers: { 'cache-control': 'max-age=1' } });
  ordinary.now = () => Date.now() + 10000;
  assert.equal(ordinary.satisfiesWithoutRevalidation(request), true);
  const privateCookie = new Policy(original, { status: 200, headers: {
    'set-cookie': 'session=private', 'cache-control': 'max-age=100',
  } }, { shared: false });
  assert.equal(privateCookie.satisfiesWithoutRevalidation(original), true);
});
