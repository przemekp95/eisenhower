import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';

const cve = 'CVE-2026-137940';
const ghsa = 'GHSA-rr9w-vmjp-9cg9';

export function approve(report, advisory, latest, probe, now) {
  assert(now < Date.parse('2026-12-31T23:00:00Z'), 'Pillow exception expired');
  const findings = report.Results.flatMap(result => result.Vulnerabilities ?? []);
  assert.equal(findings.length, 1);
  const [item] = findings;
  assert(report.Results.some(r => r.Type === 'python-pkg' && r.Vulnerabilities?.includes(item)));
  assert.equal(item.VulnerabilityID, cve);
  assert.equal(item.PkgName, 'pillow');
  assert.equal(item.InstalledVersion, '13.0.0');
  assert.equal(item.Severity, 'MEDIUM');
  assert(!item.FixedVersion);
  assert.equal(advisory.cve_id, cve);
  assert.equal(advisory.ghsa_id, ghsa);
  assert.equal(advisory.withdrawn_at, null);
  assert.equal(advisory.vulnerabilities.length, 1);
  const [affected] = advisory.vulnerabilities;
  assert.equal(affected.package.ecosystem, 'pip');
  assert.equal(affected.package.name, 'pillow');
  assert.equal(affected.first_patched_version, null);
  assert.equal(latest, '13.0.0');
  assert.equal(probe, '13.0.0:absent');
  return true;
}

const check = `
import importlib.util, pathlib, PIL
for name in ('ImageMath', '_imagingmath'):
    if importlib.util.find_spec('PIL.' + name) or any(
        p for root in PIL.__path__ for p in pathlib.Path(root).rglob(name + '.*')
    ):
        raise SystemExit('ImageMath present')
print(PIL.__version__ + ':absent')
`;

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const [, , file, image, target] = process.argv;
  const report = JSON.parse(readFileSync(file, 'utf8'));
  for (const result of report.Results) {
    for (const v of result.Vulnerabilities ?? []) {
      console.log(JSON.stringify([v.VulnerabilityID, v.PkgName, v.InstalledVersion, v.FixedVersion, v.Severity]));
    }
  }
  assert(['backend-ai-classifier', 'backend-ai-knowledge', 'backend-ai-ingest', 'backend-ai-response-rocm'].includes(target));
  const python = target === 'backend-ai-response-rocm' ? 'python3.14' : 'python3.11';
  const probe = execFileSync('docker', ['run', '--rm', '--network', 'none', '--read-only',
    '--entrypoint', python, image, '-B', '-c', check], { encoding: 'utf8', timeout: 60000 }).trim();
  const options = { encoding: 'utf8', timeout: 30000 };
  const advisory = JSON.parse(execFileSync('gh', ['api', '/advisories/' + ghsa], options));
  const latest = JSON.parse(execFileSync('curl', ['-fsS', 'https://pypi.org/pypi/pillow/json'], {
    ...options, maxBuffer: 16 * 1024 * 1024
  })).info.version;
  approve(report, advisory, latest, probe, Date.now());
  console.log(cve + ': confirmed ImageMath absent and no fixed release; expires 2026-12-31T23:00Z');
}
