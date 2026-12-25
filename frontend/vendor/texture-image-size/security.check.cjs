const assert = require('node:assert/strict');
const { test } = require('node:test');
const { mkdtempSync, writeFileSync, rmSync } = require('node:fs');
const { tmpdir } = require('node:os');
const { join } = require('node:path');
const { spawnSync } = require('node:child_process');
const { getImageSize } = require('texture-compressor/dist/cli/lib/utilities.js');

const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII=', 'base64');

test('texture compressor reads dimensions through its actual legacy file-path call', () => {
  const dir = mkdtempSync(join(tmpdir(), 'lodge-image-size-'));
  try {
    const file = join(dir, 'pixel.png');
    writeFileSync(file, png);
    assert.deepEqual(getImageSize(file), { height: 1, width: 1, type: 'png' });
  } finally {
    rmSync(dir, { recursive: true });
  }
});

test('zero-length ICNS entry is rejected instead of hanging the process', () => {
  const child = spawnSync(process.execPath, ['-e', `
    const assert = require('node:assert/strict');
    const size = require('image-size');
    const icns = Buffer.alloc(16);
    icns.write('icns', 0); icns.writeUInt32BE(16, 4); icns.write('ic07', 8);
    assert.throws(() => size(icns));
  `], { cwd: require('node:path').resolve(__dirname, '../..'), timeout: 2000, encoding: 'utf8' });
  assert.equal(child.error, undefined, child.error?.message);
  assert.equal(child.status, 0, child.stderr);
});
