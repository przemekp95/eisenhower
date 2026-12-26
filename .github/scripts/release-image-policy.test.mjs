import test from 'node:test';
import assert from 'node:assert/strict';
import { approve } from './release-image-policy.mjs';

const finding = { VulnerabilityID: 'CVE-2026-137940', PkgName: 'pillow', InstalledVersion: '13.0.0', Severity: 'MEDIUM' };
const report = { Results: [{ Type: 'python-pkg', Vulnerabilities: [finding] }] };
const evidence = {
  cve_id: 'CVE-2026-137940', ghsa_id: 'GHSA-rr9w-vmjp-9cg9', withdrawn_at: null,
  vulnerabilities: [{ package: { ecosystem: 'pip', name: 'pillow' }, first_patched_version: null }]
};
const valid = [report, evidence, '13.0.0', '13.0.0:absent', Date.parse('2026-12-31T22:59:59Z')];
test('allow only an unpatched, stripped Pillow image until the deadline', () => {
  assert.equal(approve(...valid), true);
  for (const [index, value] of [
    [4, Date.parse('2026-12-31T23:00:00Z')], [2, '13.0.1'], [3, '13.0.0:present'],
    [1, { ...evidence, vulnerabilities: [{ ...evidence.vulnerabilities[0], first_patched_version: '13.0.1' }] }],
    [0, { Results: [...report.Results, ...report.Results] }], [0, { Results: [] }],
  ]) assert.throws(() => approve(...valid.with(index, value)));
  for (const patch of [{ PkgName: 'other' }, { FixedVersion: '13.0.1' }, { Severity: 'HIGH' },
    { InstalledVersion: '12.0.0' }, { VulnerabilityID: 'CVE-2026-1' }]) {
    assert.throws(() => approve(...valid.with(0, { Results: [{ Type: 'python-pkg', Vulnerabilities: [{ ...finding, ...patch }] }] })));
  }
});

test('scan all severities and recheck saved findings before registry publication', async () => {
  const { readFileSync } = await import('node:fs');
  const release = readFileSync('.github/workflows/release.yml', 'utf8');
  assert.match(release, /--severity UNKNOWN,LOW,MEDIUM,HIGH,CRITICAL/);
  const publisher = release.split('  publish-release:')[1].split('docker push "$tag"')[0];
  assert.match(publisher, /docker load[\s\S]*node .github\/scripts\/release-image-policy.mjs "\$trivy" "\$tag" "\$name"/);
});
