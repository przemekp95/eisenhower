"""Extract a bounded subset of Gradle data to a new disposable PR directory."""
import sys
import tarfile
from pathlib import Path, PurePosixPath

allowed = ("caches/build-cache-1", "caches/modules-2", "caches/9.3.1",
           "wrapper/dists/gradle-9.3.1-bin")
dest = Path(sys.argv[1])
dest.mkdir(mode=0o700)
remaining = 6 * 1024**3
with tarfile.open(fileobj=sys.stdin.buffer, mode="r|", bufsize=1024**2) as archive:
    for count, item in enumerate(archive):
        name = PurePosixPath(item.name)
        remaining -= item.size
        if (remaining < 0 or count >= 200000 or ".." in name.parts
                or not any(name.is_relative_to(root) for root in allowed)
                or not (item.isfile() or item.isdir())):
            sys.exit("Unexpected Gradle cache entry")
        archive.extract(item, dest, filter="data")
