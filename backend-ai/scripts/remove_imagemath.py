"""Defense in depth: keep unused ImageMath modules out of production images."""
from importlib.metadata import distributions
from importlib.util import find_spec
import json
from pathlib import Path
import sys


def verified_package():
  """Reject missing, shadowed or unverified Pillow before removing optional modules."""
  packages = {Path(root, "PIL").resolve() for root in sys.path if Path(root, "PIL").is_dir()}
  records = list(distributions(name="pillow"))
  if len(records) != 1 or records[0].version != "13.1.0.dev0":
    raise RuntimeError("Expected one fixed upstream Pillow installation")
  record = records[0]
  package = record.locate_file("PIL").resolve()
  if packages != {package}:
    raise RuntimeError("Unexpected Pillow module path")
  origin = json.loads(record.read_text("direct_url.json") or "{}")
  digest = origin.get("archive_info", {}).get("hashes", {}).get("sha256")
  source = f"Pillow @ {origin.get('url')}#sha256={digest}"
  manifest = Path("requirements-pillow.txt").read_text(encoding="utf-8").splitlines()
  if not digest or source not in manifest:
    raise RuntimeError("Pillow source does not match the pinned upstream archive")
  return package


def strip_modules(require_pillow=False):
  if not require_pillow and find_spec("PIL") is None:
    return
  package = verified_package()
  for pattern in ("ImageMath.*", "_imagingmath.*", "__pycache__/ImageMath.*.pyc"):
    for path in package.glob(pattern):
      path.unlink()
  for name in ("ImageMath", "_imagingmath"):
    if find_spec(f"PIL.{name}") is not None:
      raise RuntimeError(f"PIL.{name} is still available in the image")


if __name__ == "__main__":
  if sys.argv[1:] not in (["--image"], ["--image", "--require-pillow"]):
    raise SystemExit("Only run inside a disposable image build with --image")
  strip_modules("--require-pillow" in sys.argv)
