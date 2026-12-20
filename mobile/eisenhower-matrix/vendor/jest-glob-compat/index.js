// Jest 29 reads default.sync in module suggestions and coverage thresholds.
// Provide that legacy export only in the Jest process until Expo moves to Jest 30.
const { createRequire } = require('node:module');

for (const consumer of ['jest-runtime', '@jest/reporters']) {
  const glob = createRequire(require.resolve(consumer))('glob');
  if (glob.__esModule && !glob.default) {
    Object.defineProperty(glob, 'default', { value: glob.glob });
  }
}
