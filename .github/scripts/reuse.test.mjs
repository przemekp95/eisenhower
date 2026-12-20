import test from 'node:test';
import assert from 'node:assert/strict';
import { verified } from './reuse.mjs';
import { REQUIRED_CI_JOBS } from './release-preflight.mjs';
const sha='a'.repeat(40), base='b'.repeat(40), tree='c'.repeat(40), merge='d'.repeat(40);
const repo={full_name:'owner/project'};
const success={status:'completed',conclusion:'success'};
function fixture(){
  const pr={number:1,created_at:'2026-01-01T01:00:00Z',merged_at:'2026-01-01T01:09:00Z',base:{repo,ref:'dev',sha:base},head:{repo,sha,ref:'feature'},merge_commit_sha:merge};
  const run={...success,id:42,run_attempt:1,event:'pull_request',path:'.github/workflows/ci.yml',head_sha:sha,head_commit:{id:sha,tree_id:tree},head_repository:repo,repository:repo,head_branch:'feature',created_at:pr.created_at,updated_at:pr.merged_at};
  const jobs=REQUIRED_CI_JOBS.map(name=>({...success,name,run_id:42,run_attempt:1,head_sha:sha,steps:[{...success,name:name==='test-backend-ai'?'Run repository gate':name==='test-aws-infrastructure'?'Run the repository AWS verification entry point offline':'Full verification PR 1 base '+base}]}));
  return {repo:repo.full_name,base,sha,tree,merge,pr,run,jobs};
}
test('only completed full same-tree PRs can supply evidence',()=>{
  assert.equal(verified(fixture()),true);
  for(const mutate of [x=>x.jobs.pop(),x=>x.jobs.find(j=>j.name==='test-backend-ai').steps=[],x=>x.jobs.find(j=>j.name==='test-aws-infrastructure').steps=[],x=>x.jobs[0].steps=[],x=>x.jobs[1].conclusion='failure',x=>x.run.run_attempt++,x=>x.run.event='push',x=>x.pr.head.repo={full_name:'fork'},x=>x.run.head_commit.tree_id=base,x=>x.pr.base.sha=sha,x=>x.pr.merged_at=null,x=>x.run.path='other',x=>x.jobs[2].head_sha=base]){
    const x=fixture();mutate(x);assert.equal(verified(x),false,String(mutate));
  }
});

test('dev fast-forward from the promoted parent resolves the original PR merge', async () => {
  const { evidenceSource } = await import('./reuse.mjs');
  const current = 'e'.repeat(40);
  const input = { current, outer: [base, merge], before: merge, devPush: true };
  assert.deepEqual(evidenceSource(input), { merge, ancestor: base });
  assert.equal(evidenceSource({...input, before: sha}), null);
  assert.equal(evidenceSource({...input, devPush: false}), null);
  assert.equal(evidenceSource({...input, outer: [merge]}), null);
  assert.deepEqual(evidenceSource({...input, before: base}), { merge: current, ancestor: base });
  assert.deepEqual(evidenceSource({...input, before: base, devPush: false}), { merge, ancestor: base });
});

test('only synced dev may publish cache from a verified native build', async () => {
  const { seedRun } = await import('./reuse.mjs');
  const data = fixture();
  const native = data.jobs.find(j => j.name === 'test-mobile-native-android');
  native.steps = ['Android native CI candidate APK','Verify CI candidate APK integrity',
    'Verify embedded mobile endpoints','Upload APK artifact','Upload Gradle seed'].map(name=>({...success,name}));
  const env = {GITHUB_EVENT_NAME:'push',GITHUB_REF_NAME:'dev',BASE_SHA:merge};
  assert.equal(seedRun(env, data), 42);
  for (const change of [{GITHUB_EVENT_NAME:'pull_request'},{GITHUB_REF_NAME:'master'},{BASE_SHA:base}])
    assert.equal(seedRun({...env,...change}, data), null);
  for (const step of native.steps) {
    step.conclusion='skipped';
    assert.equal(seedRun(env, data), null);
    step.conclusion='success';
  }
  data.run.run_attempt++;
  assert.equal(seedRun(env, data), null);
});
