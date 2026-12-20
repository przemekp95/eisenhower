import { test } from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';

test('native APK requires each core library on all four ABIs', () => {
  const entries = ['arm64-v8a','armeabi-v7a','x86','x86_64'].flatMap(abi =>
    ['libappmodules.so','libexpo-modules-core.so','libreactnative.so'].map(lib => 'lib/'+abi+'/'+lib));
  const check = files => spawnSync(process.execPath, ['.github/scripts/android-abi.mjs'], {
    input: files.join('\n')+'\n', encoding:'utf8'
  });
  assert.equal(check([...entries,'assets/index.android.bundle']).status, 0);
  for (const entry of entries) {
    const result = check(entries.filter(path => path !== entry));
    assert.equal(result.status, 1);
    assert.ok(result.stderr.includes(entry));
  }
});
