const assert = require('node:assert/strict');
const test = require('node:test');
const report = require('./report-pr-main.cjs');

const repo = { owner: 'example', repo: 'project' };
const sha = 'a'.repeat(40);
const run = { id: 101, run_attempt: 2, head_sha: sha, head_branch: 'main', conclusion: 'success' };
const pull = {
  number: 7,
  created_at: '2026-12-08T12:00:00Z',
  merged_at: '2026-12-08T12:07:00Z',
  merge_commit_sha: sha,
  base: { ref: 'main', repo: { full_name: 'example/project' } },
};

async function execute({
  pulls = [pull],
  finishedAt = '2026-12-08T12:09:59Z',
  conclusion = 'success',
  productionJobs = [],
  enforce = false, requiredJobs = [],
  jobs,
  commits = [],
  associated = {},
  integrationBranch,
} = {}) {
  const summaries = [];
  const warnings = [];
  const failures = [];
  const github = {
    async paginate(endpoint, params) {
      if (endpoint.startsWith('GET /repos/{owner}/{repo}/commits/')) {
        assert.deepEqual(params, { ...repo, commit_sha: params.commit_sha });
        return params.commit_sha === sha ? pulls : associated[params.commit_sha] ?? [];
      }
      if (endpoint.endsWith('/pulls/{pull_number}/commits')) {
        assert.deepEqual(params, { ...repo, pull_number: 7 });
        return commits.map(sha => ({ sha }));
      }
      assert.equal(endpoint, 'GET /repos/{owner}/{repo}/actions/runs/{run_id}/attempts/{attempt_number}/jobs');
      assert.deepEqual(params, { ...repo, run_id: 101, attempt_number: 2 });
      return jobs ?? [
        { conclusion: 'success', completed_at: finishedAt },
        { conclusion: 'success', completed_at: '2026-12-08T12:08:00Z' },
        { conclusion: 'skipped', completed_at: '2026-12-08T12:15:00Z' },
      ];
    },
  };
  const core = {
    summary: { addRaw(text) { summaries.push(text); return this; }, async write() {} },
    warning: message => warnings.push(message),
    setFailed: message => failures.push(message),
  };
  await report({ github, core, productionJobs, enforce, requiredJobs, integrationBranch, context: { repo, payload: { workflow_run: { ...run, conclusion } } } });
  return { summary: summaries.join("\n"), warnings, failures };
}

test('measures both phases, counts under ten minutes as within goal and uses the last completed job', async () => {
  const { summary, warnings } = await execute();
  assert.match(summary, /#7/);
  assert.match(summary, /7m 00s/);
  assert.match(summary, /2m 59s/);
  assert.match(summary, /9m 59s/);
  assert.deepEqual(warnings, []);
});

test('reports a breach at exactly ten minutes', async () => {
  const { summary, warnings } = await execute({ finishedAt: '2026-12-08T12:10:00Z' });
  assert.match(summary, /10m 00s/);
  assert.equal(warnings.length, 1);
});

test('skips commits without an exact merged PR on the same base', async () => {
  const { summary, warnings } = await execute({
    pulls: [{ ...pull, merge_commit_sha: 'b'.repeat(40) }, { ...pull, merged_at: null }],
  });
  assert.match(summary, /No matching merged PR/);
  assert.deepEqual(warnings, []);
});

test('reports unsuccessful main CI without counting it as green', async () => {
  const { summary, warnings } = await execute({ conclusion: 'failure' });
  assert.match(summary, /has not reached green \(failure\)/);
  assert.equal(warnings.length, 1);
});

test('uses the verified production endpoint as the delivery deadline when configured', async () => {
  const { summary, warnings } = await execute({
    productionJobs: ['production / deploy'],
    jobs: [
      { name: 'verify', conclusion: 'success', completed_at: '2026-12-08T12:09:00Z' },
      { name: 'production / deploy', conclusion: 'success', completed_at: '2026-12-08T12:10:01Z' },
    ],
  });
  assert.match(summary, /CI before production.*9m 00s/);
  assert.match(summary, /Verified production.*10m 01s/);
  assert.equal(warnings.length, 1);
});

test('flags skipped production instead of claiming deployed', async () => {
  const { summary, warnings } = await execute({
    productionJobs: ['production / deploy'],
    jobs: [
      { name: 'verify', conclusion: 'success', completed_at: '2026-12-08T12:09:00Z' },
      { name: 'production / deploy', conclusion: 'skipped', completed_at: '2026-12-08T12:09:00Z' },
    ],
  });
  assert.match(summary, /Production unavailable/);
  assert.equal(warnings.length, 1);
});

const devCommit = 'd'.repeat(40);
const earlierCommit = 'e'.repeat(40);
const release = { ...pull, head: { ...pull.base, ref: 'dev', sha: devCommit } };

function devPull(number, commit, created_at, ref = 'dev') {
  return {
    ...pull, number, created_at,
    merged_at: '2026-12-08T12:02:00Z',
    merge_commit_sha: commit,
    base: { ...pull.base, ref },
  };
}

test('times a release from the earliest included dev PR and covers the production smoke', async () => {
  const { summary, warnings } = await execute({
    pulls: [release],
    commits: [earlierCommit, devCommit],
    associated: {
      [earlierCommit]: [devPull(4, earlierCommit, '2026-12-08T11:58:00Z')],
      [devCommit]: [devPull(5, devCommit, '2026-12-08T12:01:00Z')],
    },
    productionJobs: ['smoke'],
    jobs: [
      { name: 'verify', conclusion: 'success', completed_at: '2026-12-08T12:07:45Z' },
      { name: 'smoke', conclusion: 'success', completed_at: '2026-12-08T12:08:00Z' },
    ],
  });
  assert.match(summary, /First dev PR #4/);
  assert.match(summary, /CI before production.*9m 45s/);
  assert.match(summary, /Verified production.*10m 00s/);
  assert.match(summary, /Over goal/);
  assert.equal(warnings.length, 1);
});

test('flags missing dev attribution instead of starting from the release PR', async () => {
  const { summary, warnings } = await execute({
    pulls: [release], commits: [devCommit],
    associated: { [devCommit]: [devPull(4, devCommit, '2026-12-08T11:59:00Z', 'other')] },
  });
  assert.match(summary, /First dev PR unconfirmed/);
  assert.equal(warnings.length, 1);
});

test('supports an explicitly configured integration branch', async () => {
  const { summary } = await execute({
    pulls: [{ ...release, head: { ...release.head, ref: 'integration' } }],
    integrationBranch: 'integration', commits: [devCommit],
    associated: { [devCommit]: [devPull(3, devCommit, '2026-12-08T11:59:00Z', 'integration')] },
  });
  assert.match(summary, /First integration PR #3/);
});

test('strict timing fails at ten minutes and requires every configured production job', async () => {
  const slow = await execute({ enforce:true, finishedAt:'2026-12-08T12:10:00Z' });
  assert.equal(slow.failures.length,1);
  const check = {name:'verify',conclusion:'success',completed_at:'2026-12-08T12:09:00Z'};
  const jobs = [check,{...check,name:'API'},{...check,name:'Browser',conclusion:'skipped'}];
  const options = {enforce:true, requiredJobs:['API','Browser'],jobs};
  assert.equal((await execute(options)).failures.length,1);
  jobs[2].conclusion='success';
  assert.deepEqual((await execute(options)).failures,[]);
});

test('docs exemption requires a successful marker and no production tasks', async () => {
  const check = {name:'verify',conclusion:'success',completed_at:'2026-12-08T12:09:00Z',
    steps:[{name:'Documentation only - no deployment',conclusion:'success'}]};
  const options = {enforce:true,requiredJobs:['API'],jobs:[check]};
  assert.match((await execute(options)).summary,/Documentation only/);
  check.steps[0].conclusion='skipped';
  assert.equal((await execute(options)).failures.length,1);
});
