import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { readFileSync, writeFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';
import { isDeepStrictEqual } from 'node:util';
import reviewed from './openjpeg-review.json' with { type: 'json' };
import tls from './python-ssl-review.json' with { type: 'json' };
import sqlite from './sqlite-review.json' with { type: 'json' };

import zlib from './gufo-zlib-review.json' with { type: 'json' };

function reviewedZlib(match, sbom, digest) {
  if (digest !== 'bc0d08f199b8d0e6158a5d41e7fb2559be0fe41fb3b50d9c032290ba9b88adf4') return false;
  const { locations, ...artifact } = match.artifact ?? {};
  const { epss, risk, ...vulnerability } = match.vulnerability;
  const packages = sbom.components.filter(c => c.name === 'zlib');
  return isDeepStrictEqual({ artifact, vulnerability, matchDetails: match.matchDetails }, zlib) &&
    packages.length === 1 && packages[0].purl === artifact.purl && packages[0].version === artifact.version &&
    packages[0]['bom-ref'] === artifact.purl + '&package-id=' + artifact.id;
}

function readZlibDigest(id) {
  // Read the exact Nix output without executing image code.
  const path = '/nix/store/ji36842higmp6b06hbbpmzbd59g1c07c-zlib-1.3.2/lib/libz.so.1';
  const container = execFileSync('docker', ['create', '--network=none', '--pull=never', id], {encoding: 'utf8'}).trim();
  try {
    const input = execFileSync('docker', ['cp', '-L', container + ':' + path, '-']);
    const bytes = execFileSync('tar', ['-xOf', '-'], { input });
    return createHash('sha256').update(bytes).digest('hex');
  } finally {
    execFileSync('docker', ['rm', container]);
  }
}

function reviewedTLS(match, sbom, digest) {
  if (digest !== '1c8d2a79588019edfcc4b9953ca4bb5b96b8186599b4fe5b2e5fef8761efd312') return false;
  const { locations, ...artifact } = match.artifact ?? {};
  const { epss, risk, ...vulnerability } = match.vulnerability;
  const packages = sbom.components.filter(c => c.name === artifact.name);
  return createHash('sha256').update(JSON.stringify(artifact)).digest('hex') === tls.artifactDigest &&
    isDeepStrictEqual(vulnerability, tls.vulnerability) && isDeepStrictEqual(match.matchDetails, tls.matchDetails) &&
    packages.length === 1 && packages[0].purl === tls.purl && packages[0].version === artifact.version &&
    packages[0].properties?.some(p => p.name === 'syft:metadata:pullChecksum' && p.value === 'Q17nDUMT8WCrdUilmiue0JUz3c+Gc=');
}

function reviewedSQLite(match, sbom, digest) {
  if (digest !== '5b6cb8e81b6a16b7bdb9898bb9e1841700c538fc084fe1addced8abbda361860') return false;
  // Syft's package ID varies with APK compression. Bind it to this image's
  // inventory and compare the stable APK fields and actual mapped binary.
  const { locations, id, ...artifact } = match.artifact ?? {};
  const { epss, risk, ...vulnerability } = match.vulnerability;
  if (!isDeepStrictEqual(artifact, sqlite.artifact) || !/^[0-9a-f]{16}$/.test(id)) return false;
  const packages = sbom.components.filter(c => c.name === artifact.name);
  return packages.length === 1 && packages[0].purl === artifact.purl &&
    packages[0].version === artifact.version &&
    isDeepStrictEqual(new URLSearchParams(packages[0]['bom-ref']?.split('?')[1]).getAll('package-id'), [id]) &&
    packages[0].properties?.some(
      p => p.name === 'syft:metadata:pullChecksum' && p.value === 'Q1UXowcGTCkeuwsIPonsjHLB+54Ls='
    ) && sqlite.findings.some(f => isDeepStrictEqual(f, { vulnerability, matchDetails: match.matchDetails }));
}

function probePython(tag) {
  const script = `
import hashlib, sqlite3, inspect, ssl
# Compare the installed function with upstream CPython e71fc0b3e4b3c65630396a0dab7ca347ccb6ef62.
print(hashlib.sha256((inspect.getsource(ssl.get_server_certificate).strip() + chr(10)).encode()).hexdigest())
db = sqlite3.connect(':memory:')
if db.execute("SELECT sqlite_compileoption_used('ENABLE_FTS5')").fetchone() != (0,):
    raise RuntimeError('FTS5 enabled')
db.execute("CREATE VIRTUAL TABLE control USING fts4(body)")
try:
    db.execute("CREATE VIRTUAL TABLE probe USING fts5(body)")
except sqlite3.OperationalError as error:
    if str(error) != 'no such module: fts5':
        raise
else:
    raise RuntimeError('FTS5 loaded')
paths = {line.split()[-1] for line in open('/proc/self/maps') if '/libsqlite3.so' in line}
if len(paths) != 1:
    raise RuntimeError('Ambiguous SQLite mapping')
with open(paths.pop(), 'rb') as binary:
    print(hashlib.file_digest(binary, 'sha256').hexdigest())
`;
  return execFileSync('docker', ['run', '--rm', '--pull=never', '--network=none', '--read-only',
    '--cap-drop=ALL', '--security-opt=no-new-privileges', '--entrypoint', '/usr/bin/python3',
    tag, '-I', '-B', '-c', script], { encoding: 'utf8', timeout: 30000 }).trim();
}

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

export function approve(report, sbom, { layers, imageID, name, sqliteDigest, sslDigest, zlibDigest }, now) {
  assert.equal(report.descriptor.name, 'grype');
  const status = report.descriptor.db.status;
  assert.equal(status.valid, true);
  assert.match(status.from, /^https:\/\/grype\.anchore\.io\/databases\/v6\//);
  requireFresh(status.built, now, 'database');
  const providers = report.descriptor.db.providers;
  const feeds = ['github', 'nvd'];
  const expectedDistro = name === 'backend-ai-gufo-rocm' ? '' : 'wolfi';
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
  if (name === 'backend-ai-ingest') {
    assert(!sbom.components.some(c => /(?:^|\/)(?:ffmpeg|libav(?:codec|format|device|filter|util))(?:[-.]|$)/i.test(c.name)),
      'Unexpected FFmpeg in ingest');
  }
  for (const match of report.matches) {
    if (name === 'backend-ai-gufo-rocm') {
      assert(reviewedZlib(match, sbom, zlibDigest), 'Unresolved Gufo vulnerability ' + match.vulnerability.id);
      continue;
    }
    assert(expectedDistro === 'wolfi' && (reviewedCodec(match, sbom) || reviewedSQLite(match, sbom, sqliteDigest) ||
      reviewedTLS(match, sbom, sslDigest)), 'Unresolved vulnerability');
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
  const loaded = JSON.parse(execFileSync('docker', ['image', 'inspect', tag]))[0];
  const report = JSON.parse(readFileSync(file));
  for (const { vulnerability, artifact } of report.matches ?? []) {
    console.error(JSON.stringify([vulnerability.id, vulnerability.severity, artifact?.name, artifact?.version]));
  }
  const image = { layers: loaded.RootFS.Layers, imageID, name };
  if (report.matches?.some(m => ['sqlite-libs', 'python-3.14'].includes(m.artifact?.name))) {
    [image.sslDigest, image.sqliteDigest] = probePython(loaded.Id).split('\n');
  }
  if (name === 'backend-ai-gufo-rocm' && report.matches?.some(m => m.artifact?.name === 'zlib')) {
    image.zlibDigest = readZlibDigest(loaded.Id);
  }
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
        ...(artifact.name === 'zlib' ? {
          status: 'fixed',
          action_statement: `Nixpkgs 3ec63636 contains the gzwrite patch. Verified libz.so.1 SHA-256 ${image.zlibDigest}.`,
        } : artifact.name === 'python-3.14' ? {
          status: 'fixed',
          action_statement: 'Verified CPython e71fc0b3 hostname validation against the installed ssl.get_server_certificate function.',
        } : {
          status: 'not_affected', justification: 'vulnerable_code_not_present',
          impact_statement: artifact.name === 'sqlite-libs'
            ? `FTS5 absent from loaded SQLite (sha256:${image.sqliteDigest}), checked by compile option and module probe.`
            : 'Only libopenjp2 is packaged. The OpenJPIP server is absent.',
        }),
      })),
    };
    writeFileSync(file + '.openvex.json', JSON.stringify(document, null, 2) + '\n');
  }
}
