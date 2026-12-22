"""Build-only mitigation for CVE-2026-137940. Remove with the Pillow exception."""
from importlib.util import find_spec
from pathlib import Path
import sys


def strip_modules():
  if find_spec("PIL") is None:
    return
  for root in sys.path:
    package = Path(root) / "PIL"
    if not package.is_dir():
      continue
    for pattern in ("ImageMath.*", "_imagingmath.*", "__pycache__/ImageMath.*.pyc"):
      for path in package.glob(pattern):
        path.unlink()
  for name in ("ImageMath", "_imagingmath"):
    if find_spec(f"PIL.{name}") is not None:
      raise RuntimeError(f"PIL.{name} is still available in the image")


if __name__ == "__main__":
  if sys.argv[1:] != ["--image"]:
    raise SystemExit("Only run inside a disposable image build with --image")
  strip_modules()
