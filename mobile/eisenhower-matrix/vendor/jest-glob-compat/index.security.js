require('./index.js');
const assert = require('node:assert/strict');
const { createRequire } = require('node:module');
const test = require('node:test');

for (const consumer of ['jest-runtime', '@jest/reporters', 'jest-config']) {
  test(`${consumer} can synchronously expand files with patched glob`, () => {
    const load = createRequire(require.resolve(consumer));
    const glob = load('glob');
    // Jest 29 uses both Babel default interop and named CommonJS imports.
    const api = consumer === 'jest-config' || !glob.__esModule ? glob : glob.default;
    assert.deepEqual(api.sync('package*.json', {
      cwd: process.cwd(),
      ignore: 'package-lock.json',
    }), ['package.json']);
  });
}
