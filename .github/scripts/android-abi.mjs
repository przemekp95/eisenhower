import { readFileSync } from 'node:fs';

const files = new Set(readFileSync(0, 'utf8').split(/\r?\n/));
for (const abi of ['arm64-v8a', 'armeabi-v7a', 'x86', 'x86_64']) {
  for (const library of ['libappmodules.so', 'libexpo-modules-core.so', 'libreactnative.so']) {
    const path = 'lib/' + abi + '/' + library;
    if (!files.has(path)) {
      console.error('Missing native APK entry: ' + path);
      process.exitCode = 1;
    }
  }
}
