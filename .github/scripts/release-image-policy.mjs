import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';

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
  assert.equal(report.matches.length, 0, 'Release requires zero vulnerabilities at every severity');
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
}
