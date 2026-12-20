import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtempSync, mkdirSync, writeFileSync, rmSync, symlinkSync } from 'node:fs';
import { resolve, join } from 'node:path';
import { tmpdir } from 'node:os';

test('preparation propagates each child failure and supports AI-only runs', t => {
  const dir = mkdtempSync(join(tmpdir(), 'ci-prep-'));
  t.after(() => rmSync(dir, {recursive:true, force:true}));
  mkdirSync(join(dir,'backend-ai/venv/bin'), {recursive:true});
  const script = resolve('.github/scripts/prepare-ai-ci.sh');
  for (const command of ['docker','curl','sudo','python','go','node']) {
    writeFileSync(join(dir,command), `#!/bin/bash
name=${'$'}{0##*/}
if [[ "$name" == node ]]; then name="$name-$3"; fi
if [[ "$name" == "$FAIL" ]]; then exit 23; fi
if [[ "$name" == docker && "$1" == exec ]]; then echo 1; fi
`, {mode:0o700});
  }
  symlinkSync(join(dir,'python'),join(dir,'backend-ai/venv/bin/python'));
  symlinkSync('/usr/bin/seq',join(dir,'seq'));
  writeFileSync(join(dir,'grep'), '#!/bin/bash\nif [[ "$1" == -q ]]; then exit 0; fi\nexec /usr/bin/grep "$@"\n',{mode:0o700});
  const run = (FAIL, FULL_CI='true') => spawnSync('/bin/bash',[script], {
    cwd:dir, env:{PATH:dir, GITHUB_PATH:join(dir,'path'), FAIL, FULL_CI}, timeout:5000
    }).status;
  assert.equal(run('none'),0);
  assert.equal(run('node-python','false'),0);
  for (const child of ['docker','sudo','python','node-node','node-python','go']) {
    assert.equal(run(child),23,child);
  }
});
