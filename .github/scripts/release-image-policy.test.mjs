import test from 'node:test';
import assert from 'node:assert/strict';
import { approve } from './release-image-policy.mjs';

const layers = ['sha256:' + 'a'.repeat(64)];
const digest = 'sha256:' + 'b'.repeat(64);
const imageID = 'sha256:6779e93c018f4b915f5f1aeb9e174c19a24ddc8050d3a9db9cd3d727fdf3b81f';
const image = { layers, imageID, name: 'backend-ai-classifier' };
const now = Date.parse('2027-01-03T00:00:00Z');

function evidence() {
  const config = Buffer.from(JSON.stringify({ rootfs: { diff_ids: layers } })).toString('base64');
  const report = {
    matches: [],
    source: { type: 'image', target: { config, imageID, manifestDigest: digest } },
    distro: { name: 'wolfi' },
    descriptor: {
      name: 'grype',
      configuration: {
        'match-upstream-kernel-headers': true, ignore: null, exclude: [],
        'only-fixed': false, 'only-notfixed': false, 'ignore-wontfix': '',
      },
      db: {
        status: { valid: true, built: '2027-01-01T00:00:00Z', from: 'https://grype.anchore.io/databases/v6/data.tar.zst' },
        providers: {
          github: { captured: '2027-01-01T00:00:00Z' },
          nvd: { captured: '2027-01-01T00:00:00Z' },
          wolfi: { captured: '2027-01-01T00:00:00Z' },
        },
      },
    },
  };
  const sbom = {
    bomFormat: 'CycloneDX', metadata: { component: { type: 'container', version: digest } },
    components: [{ type: 'library', name: 'python-3.11', version: '3.11.0' }],
  };
  return { report, sbom };
}

test('allow a complete clean image with a database exactly 48 hours old', () => {
  const { report, sbom } = evidence();
  assert.equal(approve(report, sbom, image, now), true);
  assert.throws(() => approve(report, sbom, image, now + 1));
  assert.throws(() => approve(report, sbom, image, Date.parse('2026-12-31T23:59:59Z')));
  for (const patch of [{ valid: false }, { built: 'unknown' }, { from: 'https://grype.anchore.io.invalid/' }]) {
    const sample = evidence();
    Object.assign(sample.report.descriptor.db.status, patch);
    assert.throws(() => approve(sample.report, sbom, image, now));
  }
});

test('reject findings of any severity, suppressions and incomplete reports', () => {
  const { report, sbom } = evidence();
  const finding = { vulnerability: { id: 'CVE-2026-137940', severity: 'Medium' }, artifact: { name: 'pillow' } };
  for (const patch of [
    { matches: undefined }, { matches: {} }, { matches: [finding] }, { ignoredMatches: [finding] },
    { matches: [{ vulnerability: { severity: 'Unknown' } }] }, { matches: [{ vulnerability: { severity: 'Low' } }] },
  ]) assert.throws(() => approve({ ...report, ...patch }, sbom, image, now));
});

test('reject a missing inventory or evidence for another SBOM or loaded image', () => {
  const { report, sbom } = evidence();
  assert.throws(() => approve(report, { ...sbom, components: [] }, image, now));
  assert.throws(() => approve(report, { ...sbom, components: [{ type: 'file', name: '/bin/app' }] }, image, now));
  assert.throws(() => approve(report, sbom, { ...image, layers: [digest] }, now));
  sbom.metadata.component.version = layers[0];
  assert.throws(() => approve(report, sbom, image, now));
});

test('reject alerts, filtered scans, stale or missing feeds, and a different image config', () => {
  const { report, sbom } = evidence();
  assert.throws(() => approve({ ...report, alertsByPackage: [{}] }, sbom, image, now));
  assert.throws(() => approve(report, sbom, { ...image, imageID: digest }, now));
  for (const patch of [
    { 'only-fixed': true }, { 'only-notfixed': true }, { 'ignore-wontfix': 'all' },
    { ignore: [{}] }, { exclude: ['**/*'] }, { 'match-upstream-kernel-headers': false },
  ]) {
    const sample = evidence();
    Object.assign(sample.report.descriptor.configuration, patch);
    assert.throws(() => approve(sample.report, sbom, image, now));
  }
  for (const key of ['wolfi', 'github', 'nvd']) {
    const sample = evidence();
    sample.report.descriptor.db.providers[key].captured = '2026-12-31T23:59:59Z';
    assert.throws(() => approve(sample.report, sbom, image, now));
    delete sample.report.descriptor.db.providers[key];
    assert.throws(() => approve(sample.report, sbom, image, now));
  }
});

test('only the scratch Gufo image can omit the distro feed', () => {
  const { report, sbom } = evidence();
  report.distro.name = '';
  assert.throws(() => approve(report, sbom, image, now));
  assert.equal(approve(report, sbom, { ...image, name: 'backend-ai-gufo-rocm' }, now), true);
  report.distro.name = 'wolfi';
  assert.equal(approve(report, sbom, { ...image, name: 'web' }, now), true);
  report.distro.name = 'alpine';
  assert.throws(() => approve(report, sbom, { ...image, name: 'web' }, now));
});

import reviewed from './openjpeg-review.json' with { type: 'json' };

test('only the reviewed Wolfi codec without the JPIP server qualifies', () => {
  const { report, sbom } = evidence();
  const { purl, name, version } = reviewed[0].artifact;
  sbom.components.push({ type: 'library', purl, name, version, properties: [
    { name: 'syft:metadata:pullChecksum', value: 'Q1sMxyyzub4kq/PYniMarQgRG2Bsk=' },
  ] });
  report.matches = structuredClone(reviewed);
  assert.equal(approve(report, sbom, image, now), true);
  for (const change of [
    m => m.artifact.metadata.files.push({ path: '/usr/bin/opj_server' }),
    m => m.vulnerability.description += ' Also affects codec.',
    m => m.artifact.version = '2.5.4-r6',
  ]) {
    report.matches = structuredClone(reviewed);
    change(report.matches[0]);
    assert.throws(() => approve(report, sbom, image, now));
  }
  report.matches = reviewed;
  sbom.components.at(-1).properties = [];
  assert.throws(() => approve(report, sbom, image, now));
});

test('reject a Gufo closure bringing FFmpeg back even without CVEs', () => {
  const { report, sbom } = evidence();
  report.distro.name = '';
  sbom.components.push({ type: 'library', name: 'ffmpeg', version: '8' });
  assert.throws(() => approve(report, sbom, { ...image, name: 'backend-ai-gufo-rocm' }, now));
});

import sqlite from './sqlite-review.json' with { type: 'json' };

test('SQLite FTS5 evidence requires the exact package, advisory and runtime digest', () => {
  const { report, sbom } = evidence();
  const { purl, name, version } = sqlite.artifact;
  const component = { type: 'library', purl, name, version,
    'bom-ref': purl + '&package-id=0123456789abcdef', properties: [
    { name: 'syft:metadata:pullChecksum', value: 'Q1UXowcGTCkeuwsIPonsjHLB+54Ls=' },
  ] };
  sbom.components.push(component);
  report.matches = sqlite.findings.map(f => ({ ...structuredClone(f), artifact: { ...sqlite.artifact, id: '0123456789abcdef' } }));
  const proof = { ...image, sqliteDigest: '5b6cb8e81b6a16b7bdb9898bb9e1841700c538fc084fe1addced8abbda361860' };
  assert.throws(() => approve(report, sbom, image, now));
  assert.equal(approve(report, sbom, proof, now), true);
  component['bom-ref'] += '0';
  assert.throws(() => approve(report, sbom, proof, now));
  component['bom-ref'] = component['bom-ref'].slice(0, -1);
  component.properties[0].value += 'x';
  assert.throws(() => approve(report, sbom, proof, now));
  component.properties[0].value = component.properties[0].value.slice(0, -1);
  report.matches[0].vulnerability.description += ' Also affects core.';
  assert.throws(() => approve(report, sbom, proof, now));
});

test('the Python TLS fix cannot qualify another runtime or a missing inventory', () => {
  const { report, sbom } = evidence();
  report.matches = [{ artifact: { name: 'python-3.14' }, vulnerability: { id: 'CVE-2026-19552' } }];
  assert.throws(() => approve(report, sbom, { ...image, sslDigest: 'a'.repeat(64) }, now));
});

import zlib from './gufo-zlib-review.json' with { type: 'json' };

test('only the exact patched Nix derivation and binary qualify for Gufo', () => {
  const { report, sbom } = evidence();
  report.distro.name = '';
  const { purl, id, name, version } = zlib.artifact;
  sbom.components.push({ type: 'library', name, version, purl, 'bom-ref': purl + '&package-id=' + id });
  report.matches = [structuredClone(zlib)];
  const gufo = { ...image, name: 'backend-ai-gufo-rocm' };
  assert.throws(() => approve(report, sbom, gufo, now));
  gufo.zlibDigest = 'bc0d08f199b8d0e6158a5d41e7fb2559be0fe41fb3b50d9c032290ba9b88adf4';
  assert.equal(approve(report, sbom, gufo, now), true);
  report.matches[0].vulnerability.description += ' New scope.';
  assert.throws(() => approve(report, sbom, gufo, now));
});

test('reject bundled video codecs in document ingestion even without a CVE', () => {
  const { report, sbom } = evidence();
  sbom.components.push({ type: 'file', name: '/opt/python/opencv_python.libs/libavcodec-e863e0e1.so.63.1.102' });
  assert.throws(() => approve(report, sbom, { ...image, name: 'backend-ai-ingest' }, now));
});
