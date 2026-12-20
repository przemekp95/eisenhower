import { execFileSync } from 'node:child_process';
import { appendFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';
import { REQUIRED_CI_JOBS } from './release-preflight.mjs';

const passed = x => x.status === 'completed' && x.conclusion === 'success';
export function verified({repo,base,sha,tree,merge,pr,run,jobs}) {
  return pr.base.repo.full_name === repo && pr.head.repo.full_name === repo &&
    pr.base.ref === 'dev' && pr.base.sha === base && pr.head.sha === sha &&
    pr.merge_commit_sha === merge && !!pr.merged_at && passed(run) &&
    run.run_attempt === 1 && run.event === 'pull_request' &&
    run.path === '.github/workflows/ci.yml' && run.head_branch === pr.head.ref &&
    run.repository.full_name === repo && run.head_repository.full_name === repo &&
    run.head_sha === sha && run.head_commit.id === sha && run.head_commit.tree_id === tree &&
    Date.parse(pr.created_at) <= Date.parse(run.created_at) &&
    Date.parse(run.created_at) <= Date.parse(run.updated_at) &&
    Date.parse(run.updated_at) <= Date.parse(pr.merged_at) &&
    jobs.every(j => passed(j) && j.run_id === run.id && j.run_attempt === 1 && j.head_sha === sha) &&
    REQUIRED_CI_JOBS.every(name => jobs.filter(j => j.name === name).length === 1) &&
    jobs.find(j => j.name === 'test-backend-ai').steps.some(s =>
      passed(s) && s.name === 'Run repository gate') &&
    jobs.find(j => j.name === 'test-aws-infrastructure').steps.some(s =>
      passed(s) && s.name === 'Run the repository AWS verification entry point offline') &&
    jobs.find(j => j.name === 'resolve-run-mode').steps.some(s =>
      passed(s) && s.name === 'Full verification PR '+pr.number+' base '+base);
}
function command(bin,...args) {
  return execFileSync(bin,args,{encoding:'utf8',timeout:15000,maxBuffer:8*1024*1024}).trim();
}
export function evidenceSource({ current, outer, before, devPush }) {
  if (outer.length !== 2) return null;
  const [ancestor, promoted] = outer;
  // Sync advances dev from the second parent of the master merge.
  if (devPush && before === promoted) return { merge: promoted, ancestor };
  if (before !== ancestor) return null;
  return { merge: devPush ? current : promoted, ancestor };
}

export function seedRun(env, data) {
  if (env.GITHUB_EVENT_NAME !== 'push' || env.GITHUB_REF_NAME !== 'dev' ||
      env.BASE_SHA !== data.merge || !verified(data)) return null;
  const native = data.jobs.find(job => job.name === 'test-mobile-native-android');
  const required = ['Android native CI candidate APK', 'Verify CI candidate APK integrity',
    'Verify embedded mobile endpoints', 'Upload APK artifact', 'Upload Gradle seed'];
  return required.every(name => native.steps?.some(step => step.name === name && passed(step)))
    ? data.run.id : null;
}

function decide(env) {
  const {GITHUB_REPOSITORY:repo,GITHUB_SHA:current,GITHUB_EVENT_NAME:event,GITHUB_REF_NAME:ref}=env;
  const promotion=event==='pull_request' && env.GITHUB_BASE_REF==='master' && env.GITHUB_HEAD_REF==='dev';
  if (!promotion && !(event==='push' && ['master','dev'].includes(ref))) return false;
  const rev = spec => command('git','rev-parse','--verify',spec);
  const parents = id => command('git','show','-s','--format=%P',id).split(' ');
  const api = path => JSON.parse(command('gh','api','repos/'+repo+'/'+path));
  const tree=rev(current+'^{tree}');
  const outer=parents(current);
  const source = evidenceSource({
    current, outer, before: env.BASE_SHA, devPush: ref === 'dev' && event === 'push',
  });
  if (!source) return false;
  const { merge, ancestor } = source;
  const pair=parents(merge);
  if(pair.length!==2) return false;
  const [base,sha]=pair;
  if(rev(merge+'^{tree}')!==tree || rev(sha+'^{tree}')!==tree ||
     command('git','merge-base',base,ancestor)!==ancestor) return false;
  const pulls=api('pulls?state=closed&base=dev&sort=updated&direction=desc&per_page=30')
    .filter(p=>p.merge_commit_sha===merge);
  if(pulls.length!==1) return false;
  const runs=api('actions/runs?event=pull_request&head_sha='+sha+'&per_page=100');
  if(runs.total_count!==runs.workflow_runs.length) return false;
  const matches=runs.workflow_runs.filter(r=>r.path==='.github/workflows/ci.yml');
  if(matches.length!==1) return false;
  const run=matches[0];
  const age=Date.now()-Date.parse(run.updated_at);
  if(!Number.isFinite(age) || age < 0 || age > 3600000) return false;
  const page=api('actions/runs/'+run.id+'/attempts/1/jobs?per_page=100');
  const data = {repo,base,sha,tree,merge,pr:pulls[0],run,jobs:page.jobs};
  if(page.total_count!==page.jobs.length || !verified(data)) return false;
  const seed = seedRun(env, data);
  if (Number.isSafeInteger(seed)) appendFileSync(env.GITHUB_OUTPUT, 'seed_run='+seed+'\n');
  console.log('Verified full CI run',run.id,'tree',tree);
  appendFileSync(env.GITHUB_STEP_SUMMARY,'Full verification [run '+run.id+'](https://github.com/'+repo+'/actions/runs/'+run.id+') for tree '+tree+'\n');
  return true;
}
if(process.argv[1] && import.meta.url===pathToFileURL(process.argv[1]).href){
  let confirmed=false;
  try { confirmed=decide(process.env); } catch { console.warn('Evidence unavailable. Running normal CI.'); }
  appendFileSync(process.env.GITHUB_OUTPUT,'confirmed='+confirmed+'\n');
}
