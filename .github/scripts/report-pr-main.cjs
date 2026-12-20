const targetSeconds = 600;

function duration(seconds) {
  return `${Math.floor(seconds / 60)}m ${String(seconds % 60).padStart(2, '0')}s`;
}

async function firstIntegrationPull(github, coordinates, release, branch, repository) {
  if (release.head.repo?.full_name.toLowerCase() !== repository) return undefined;

  const commits = await github.paginate('GET /repos/{owner}/{repo}/pulls/{pull_number}/commits', {
    ...coordinates, pull_number: release.number,
  });
  // This endpoint can truncate releases of 250 commits or more.
  if (commits.length >= 250 || commits.at(-1)?.sha !== release.head.sha) return undefined;

  let first;
  for (const { sha } of commits) {
    const linked = await github.paginate('GET /repos/{owner}/{repo}/commits/{commit_sha}/pulls', {
      ...coordinates, commit_sha: sha,
    });
    for (const pull of linked) {
      const openedAt = Date.parse(pull.created_at);
      const integratedAt = Date.parse(pull.merged_at);
      if (pull.base.ref === branch && pull.base.repo.full_name.toLowerCase() === repository &&
          pull.merge_commit_sha === sha && openedAt <= integratedAt &&
          integratedAt <= Date.parse(release.merged_at) &&
          (!first || openedAt < Date.parse(first.created_at))) {
        first = pull;
      }
    }
  }
  return first;
}

module.exports = async function reportPrMain({
  github, context, core, productionJobs = [], requiredJobs = [], enforce = false, integrationBranch = 'dev',
}) {
  const signal = message => enforce ? core.setFailed(message) : core.warning(message);
  const alternatives = productionJobs;
  productionJobs = [...alternatives, ...requiredJobs];
  const run = context.payload.workflow_run;
  const { owner, repo } = context.repo;
  const repository = `${owner}/${repo}`.toLowerCase();
  const pulls = await github.paginate('GET /repos/{owner}/{repo}/commits/{commit_sha}/pulls', {
    owner, repo, commit_sha: run.head_sha,
  });
  const matches = pulls.filter(pull =>
    pull.merged_at && pull.merge_commit_sha === run.head_sha &&
    pull.base.ref === run.head_branch && pull.base.repo.full_name.toLowerCase() === repository
  );
  if (matches.length !== 1) {
    if (enforce) core.setFailed("Unconfirmed PR origin");
    await core.summary.addRaw('No matching merged PR could be uniquely identified for this commit.').write();
    return;
  }

  const [pull] = matches;
  if (run.conclusion !== 'success' && !productionJobs.length) {
    const message = `PR #${pull.number} has not reached green (${run.conclusion}).`;
    signal(message);
    await core.summary.addRaw(message).write();
    return;
  }

  let origin = pull;
  const usesIntegrationBranch = pull.head?.ref === integrationBranch;
  if (usesIntegrationBranch) {
    origin = await firstIntegrationPull(github, { owner, repo }, pull, integrationBranch, repository);
    if (!origin) {
      const message = `PR #${pull.number}: First ${integrationBranch} PR unconfirmed. Delivery time is incomplete.`;
      signal(message);
      await core.summary.addRaw(message).write();
      return;
    }
  }

  const jobs = await github.paginate('GET /repos/{owner}/{repo}/actions/runs/{run_id}/attempts/{attempt_number}/jobs', {
    owner, repo, run_id: run.id, attempt_number: run.run_attempt,
  });
  const active = jobs.filter(job => job.conclusion !== 'skipped');
  const ci = active.filter(job => !productionJobs.includes(job.name));
  const production = active.filter(job => productionJobs.includes(job.name));
  const completeAt = checks => checks.length && checks.every(job => job.conclusion === 'success')
    ? Math.max(...checks.map(job => Date.parse(job.completed_at)))
    : NaN;
  const ciAt = completeAt(ci);
  const docs = ci.some(job => job.name === 'verify' && job.conclusion === 'success' &&
    job.steps?.some(step => step.name === 'Documentation only - no deployment' && step.conclusion === 'success'));
  if (docs && !production.length && run.conclusion === 'success' && Number.isFinite(ciAt)) {
    await core.summary.addRaw('Documentation only - no deployment.').write();
    return;
  }
  const markers = ci.filter(job => job.name === 'verify' && job.conclusion === 'success')
    .flatMap(job => job.steps || []).filter(step => step.conclusion === 'success' &&
      ['Timing report only - no deployment', 'Separate release - no deployment'].includes(step.name));
  // GitHub can report a skipped reusable workflow by its caller job name.
  const skipped = name => jobs.some(job => job.conclusion === 'skipped' &&
    (job.name === name || job.name === name.split(' / ')[0]));
  if (markers.length === 1 && productionJobs.length && productionJobs.every(skipped) &&
      !production.length && run.conclusion === 'success' && Number.isFinite(ciAt)) {
    await core.summary.addRaw(markers[0].name + '.').write();
    return;
  }
  const contains = name => production.some(job => job.name === name);
  const confirmed = requiredJobs.every(contains) && (!alternatives.length || alternatives.some(contains));
  const productionAt = confirmed ? completeAt(production) : NaN;
  const finishedAt = productionJobs.length ? Math.max(ciAt, productionAt) : ciAt;
  const startedAt = Date.parse(origin.created_at);
  const mergedAt = Date.parse(pull.merged_at);
  if (productionJobs.length && (run.conclusion !== 'success' || !Number.isFinite(finishedAt))) {
    const ciResult = Number.isFinite(ciAt) && ciAt >= mergedAt && mergedAt >= startedAt
      ? duration((ciAt - startedAt) / 1000)
      : 'not green';
    const message = `PR #${pull.number}: Production unavailable or unverified (${run.conclusion}).`;
    signal(message);
    await core.summary.addRaw(`${message}\n\nCI before production: ${ciResult}.`).write();
    return;
  }
  if (!(startedAt <= mergedAt && mergedAt <= finishedAt) || !Number.isFinite(finishedAt)) {
    const message = `PR #${pull.number} has incomplete or inconsistent timing data.`;
    signal(message);
    await core.summary.addRaw(message).write();
    return;
  }

  const untilMerge = (mergedAt - startedAt) / 1000;
  const afterMerge = (finishedAt - mergedAt) / 1000;
  const total = untilMerge + afterMerge;
  const result = total < targetSeconds ? 'Within goal' : 'Over goal';
  if (total >= targetSeconds) {
    signal(`PR #${pull.number} took ${duration(total)} to complete delivery. The goal is under 10 minutes.`);
  }

  await core.summary.addRaw([
    `## PR #${pull.number} to green on \`${run.head_branch}\``,
    '',
    usesIntegrationBranch
      ? `First ${integrationBranch} PR #${origin.number} · Release PR #${pull.number}`
      : `Starting PR #${pull.number}`,
    '',
    '| Phase | Duration |',
    '| --- | ---: |',
    `| PR opened → merge | ${duration(untilMerge)} |`,
    ...(productionJobs.length ? [
      `| PR opened → CI before production | ${duration((ciAt - startedAt) / 1000)} |`,
      `| PR opened → Verified production | ${duration((productionAt - startedAt) / 1000)} |`,
      `| Merge → verified delivery | ${duration(afterMerge)} |`,
    ] : [`| Merge → green | ${duration(afterMerge)} |`]),
    `| Total | ${duration(total)} |`,
    '',
    `**${result}** · Goal: under 10m 00s · CI attempt: ${run.run_attempt}`,
  ].join('\n')).write();
};
