"""Use npm's locked minimatch instead of the outdated copy bundled with CDK."""
import base64
import hashlib
import io
import json
from pathlib import Path
import subprocess
import tarfile
import tempfile

VERSION = "2.279.0"
SHA512 = "beYzen9rzw7GAtLypYJAC3jEGlH9jLtI0bx/dHt2EP74nZhvd3dJGSsUGSfxYRPzMo1ZngxMQKQEd/7/opUDNg=="
DEST = Path(__file__).resolve().parent
with tempfile.TemporaryDirectory(dir=DEST) as tmp:
    root = Path(tmp)
    subprocess.run(["npm", "pack", "--ignore-scripts", "--silent",
                    f"aws-cdk-lib@{VERSION}"], check=True, cwd=root)
    archive = root / f"aws-cdk-lib-{VERSION}.tgz"
    if hashlib.sha512(archive.read_bytes()).digest() != base64.b64decode(SHA512):
        raise SystemExit("Unexpected upstream CDK archive")
    output = root / f"aws-cdk-lib-{VERSION}.tar"
    with tarfile.open(archive) as source, tarfile.open(output, "w") as target:
        for entry in source:
            if entry.name.startswith(("package/node_modules/minimatch/",
                                      "package/node_modules/balanced-match/",
                                      "package/node_modules/brace-expansion/",
                                      "package/node_modules/@isaacs/nonrecursive-glob-match/")):
                continue
            data = source.extractfile(entry) if entry.isfile() else None
            if entry.name == "package/package.json":
                package = json.load(data)
                package["bundleDependencies"].remove("minimatch")
                data = io.BytesIO(json.dumps(package, separators=(",", ":")).encode())
                entry.size = len(data.getvalue())
            target.addfile(entry, data)
    output.replace(DEST / output.name)
