"""Unbundle minimatch until upstream CDK ships a patched copy."""

import hashlib
import io
import json
import tarfile
from base64 import b64decode
from pathlib import Path
from urllib.request import urlopen

# Original npm lock integrity. npm ci independently checks the rebuilt archive.
URL = "https://registry.npmjs.org/aws-cdk-lib/-/aws-cdk-lib-2.279.0.tgz"
SHA512 = "beYzen9rzw7GAtLypYJAC3jEGlH9jLtI0bx/dHt2EP74nZhvd3dJGSsUGSfxYRPzMo1ZngxMQKQEd/7/opUDNg=="
EXCLUDED = tuple(
    f"package/node_modules/{name}/"
    for name in (
        "minimatch",
        "@isaacs/nonrecursive-glob-match",
        "brace-expansion",
        "balanced-match",
    )
)


def prepare():
    with urlopen(URL, timeout=60) as response:
        source = response.read()
    if hashlib.sha512(source).digest() != b64decode(SHA512):
        raise SystemExit("Unexpected upstream aws-cdk-lib integrity")

    target = Path(__file__).parent / "dist/aws-cdk-lib.tar"
    target.parent.mkdir(exist_ok=True)
    with (
        tarfile.open(fileobj=io.BytesIO(source), mode="r:gz") as original,
        tarfile.open(target, "w") as rebuilt,
    ):
        for entry in original:
            if entry.name.startswith(EXCLUDED):
                continue
            data = original.extractfile(entry)
            if entry.name == "package/package.json":
                manifest = json.load(data)
                # Keep the upstream dependency range and resolve via package-lock.
                manifest["bundleDependencies"].remove("minimatch")
                content = json.dumps(manifest, separators=(",", ":")).encode()
                entry.size = len(content)
                data = io.BytesIO(content)
            rebuilt.addfile(entry, data)


if __name__ == "__main__":
    prepare()
