import { test } from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync, spawnSync } from 'node:child_process';
import { mkdtempSync, mkdirSync, rmSync, writeFileSync, symlinkSync, readFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

test('seed import accepts Gradle data but rejects startup files and links', t => {
  const dir = mkdtempSync(join(tmpdir(), 'gradle-'));
  t.after(() => rmSync(dir, {recursive:true, force:true}));
  mkdirSync(join(dir,'caches/build-cache-1'), {recursive:true});
  writeFileSync(join(dir,'caches/build-cache-1/item'),'result');
  writeFileSync(join(dir,'init.gradle'),'unexpected');
  symlinkSync('/tmp',join(dir,'caches/build-cache-1/link'));
  function unpack(member, dest) {
    const input = execFileSync('tar',['-cf','-','-C',dir,member]);
    return spawnSync('python3',['.github/scripts/import-gradle.py',join(dir,dest)],{input});
  }
  assert.equal(unpack('caches/build-cache-1/item','valid').status,0);
  assert.equal(readFileSync(join(dir,'valid/caches/build-cache-1/item'),'utf8'),'result');
  assert.equal(unpack('init.gradle','startup').status,1);
  assert.equal(unpack('caches/build-cache-1/link','links').status,1);
});
