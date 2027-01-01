import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { readFileSync, writeFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';

import { isDeepStrictEqual } from 'node:util';
import reviewed from './openjpeg-review.json' with { type: 'json' };

function reviewedCodec(match, sbom) {
  // File inventory and CPE matcher must still describe the reviewed codec-only APK.
  const { locations, ...artifact } = match.artifact ?? {};
  const { epss, risk, ...vulnerability } = match.vulnerability;
  const snapshot = { artifact, vulnerability, matchDetails: match.matchDetails };
  if (!reviewed.some(entry => isDeepStrictEqual(entry, snapshot))) return false;
  const packages = sbom.components.filter(item => item.name === 'openjpeg');
  return packages.length === 1 && packages[0].purl === artifact.purl &&
    packages[0].version === artifact.version && packages[0].properties?.some(
      p => p.name === 'syft:metadata:pullChecksum' && p.value === 'Q1sMxyyzub4kq/PYniMarQgRG2Bsk='
    );
}

function requireFresh(timestamp, now, label) {
  const age = now - Date.parse(timestamp);
  assert(age >= 0 && age <= 48 * 3600000, 'Invalid or stale Grype ' + label);
}

export function approve(report, sbom, { layers, imageID, name }, now) {
  assert.equal(report.descriptor.name, 'grype');
  const status = report.descriptor.db.status;
  assert.equal(status.valid, true);
  assert.match(status.from, /^https:\/\/grype\.anchore\.io\/databases\/v6\//);
  requireFresh(status.built, now, 'database');
  const providers = report.descriptor.db.providers;
  const feeds = ['github', 'nvd'];
  const expectedDistro = name === 'backend-ai-gufo-rocm' ? '' : name === 'web' ? 'alpine' : 'wolfi';
  assert.equal(report.distro.name, expectedDistro, 'Unexpected distribution for ' + name);
  if (expectedDistro) feeds.push(expectedDistro);
  for (const key of feeds) requireFresh(providers[key]?.captured, now, key);

  const settings = report.descriptor.configuration;
  assert.equal(settings['match-upstream-kernel-headers'], true);
  assert.equal(settings['only-fixed'], false);
  assert.equal(settings['only-notfixed'], false);
  assert.equal(settings['ignore-wontfix'], '');
  assert.deepEqual(settings.ignore ?? [], []);
  assert.deepEqual(settings.exclude, []);
  assert.deepEqual(report.alertsByPackage ?? [], [], 'Grype package alerts');

  assert.equal(sbom.bomFormat, 'CycloneDX');
  assert.equal(sbom.metadata.component.type, 'container');
  assert(Array.isArray(sbom.components) && sbom.components.some(
    component => component.type === 'library' && component.name && component.version
  ), 'Missing package inventory');
  assert.equal(report.source.type, 'image');
  const target = report.source.target;
  assert.match(target.manifestDigest, /^sha256:[a-f0-9]{64}$/);
  assert.equal(sbom.metadata.component.version, target.manifestDigest);
  // Docker save/load can change manifest digests. Compare the immutable filesystem layers.
  const bytes = Buffer.from(target.config, 'base64');
  assert.equal('sha256:' + createHash('sha256').update(bytes).digest('hex'), imageID);
  assert.equal(target.imageID, imageID);
  const config = JSON.parse(bytes);
  assert(Array.isArray(layers) && layers.length > 0);
  assert.deepEqual(config.rootfs.diff_ids, layers, 'Inventory differs from loaded image');

  assert(Array.isArray(report.matches), 'Missing Grype results');
  assert.deepEqual(report.ignoredMatches ?? [], [], 'Suppressed vulnerabilities');
  if (name === 'backend-ai-gufo-rocm') {
    assert(!sbom.components.some(c => /^ffmpeg(?:-|$)/i.test(c.name)), 'Unexpected FFmpeg in Gufo');
  }
  for (const match of report.matches) {
    assert(expectedDistro === 'wolfi' && reviewedCodec(match, sbom), 'Unresolved vulnerability');
  }
  return true;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const [, , file, sbom, tag, archive, name] = process.argv;
  // Docker's .Id may identify the OCI manifest rather than the config blob.
  const entries = JSON.parse(execFileSync('tar', ['-xOf', archive, '--occurrence=1', 'manifest.json']));
  assert.equal(entries.length, 1);
  const match = /^(?:blobs\/sha256\/([a-f0-9]{64})|([a-f0-9]{64})\.json)$/.exec(entries[0].Config);
  assert(match, 'Expected a content-addressed image config');
  const imageID = 'sha256:' + (match[1] ?? match[2]);
  const layers = execFileSync('docker', ['image', 'inspect', '--format', '{{json .RootFS.Layers}}', tag]);
  const report = JSON.parse(readFileSync(file));
  for (const { vulnerability, artifact } of report.matches ?? []) {
    console.error(JSON.stringify([vulnerability.id, vulnerability.severity, artifact?.name, artifact?.version]));
  }
  const image = { layers: JSON.parse(layers), imageID, name };
  approve(report, JSON.parse(readFileSync(sbom)), image, Date.now());
  // Recreate from the validated inputs after docker load. Never trust a supplied VEX.
  if (report.matches.length) {
    const timestamp = new Date().toISOString();
    const document = {
      '@context': 'https://openvex.dev/ns/v0.2.0',
      '@id': 'urn:sha256:' + createHash('sha256').update(readFileSync(file)).digest('hex'),
      author: 'https://github.com/przemekp95/eisenhower', timestamp, version: 1,
      statements: report.matches.map(({ vulnerability, artifact }) => ({
        vulnerability: { '@id': vulnerability.dataSource, name: vulnerability.id },
        products: [{ '@id': 'urn:' + imageID, subcomponents: [{ '@id': artifact.purl }] }],
        status: 'not_affected', justification: 'vulnerable_code_not_present',
        impact_statement: 'Only libopenjp2 is packaged. The OpenJPIP server is absent.',
      })),
    };
    writeFileSync(file + '.openvex.json', JSON.stringify(document, null, 2) + '\n');
  }
}
