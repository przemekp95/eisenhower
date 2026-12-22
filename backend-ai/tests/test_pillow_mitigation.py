from datetime import datetime, timezone
from pathlib import Path
import os
import shutil
import subprocess
import sys

import PIL
import pytest

from scripts import production_dependency_audit as audit


ROOT = Path(__file__).resolve().parents[1]
PIN = {"pillow": ("Pillow", "13.0.0")}


@pytest.fixture
def report(monkeypatch):
  monkeypatch.setattr(audit, "_utc_now", lambda: datetime(2026, 12, 31, 22, 59, tzinfo=timezone.utc), raising=False)
  return {"dependencies": [{"name": "Pillow", "version": "13.0.0", "vulns": [{
    "id": "CVE-2026-137940", "aliases": ["GHSA-rr9w-vmjp-9cg9"],
    "description": "ImageMath", "fix_versions": [],
  }]}]}


def test_pillow_deadline(report, monkeypatch):
  assert audit.validate_audit_report(report, PIN) == ({}, {"pillow": "13.0.0/CVE-2026-137940"})
  monkeypatch.setattr(audit, "_utc_now", lambda: datetime(2026, 12, 31, 23, tzinfo=timezone.utc))
  with pytest.raises(audit.AuditPolicyError):
    audit.validate_audit_report(report, PIN)


@pytest.mark.parametrize("change", ["fix", "unknown", "alias", "missing", "extra", "version", "indirect"])
def test_pillow_exception_rejects_drift(report, change):
  dependency = report["dependencies"][0]
  finding = dependency["vulns"][0]
  if change == "fix":
    finding["fix_versions"] = ["13.0.1"]
  elif change == "unknown":
    finding["id"] = "other"
  elif change == "alias":
    finding["aliases"] = []
  elif change == "missing":
    del finding["fix_versions"]
  elif change == "extra":
    dependency["vulns"].append(finding.copy())
  elif change == "version":
    dependency["version"] = "12.0.0"
  with pytest.raises(audit.AuditPolicyError):
    audit.validate_audit_report(report, {} if change == "indirect" else PIN)


@pytest.mark.parametrize("source", [
  "from PIL import ImageMath as math", "import PIL._imagingmath", "from PIL.ImageMath import eval",
  'importlib.import_module("PIL.ImageMath")',
])
def test_forbid_imagemath(source, tmp_path):
  (tmp_path / "example.py").write_text(source)
  with pytest.raises(audit.AuditPolicyError):
    audit.validate_exception_usage_boundaries([tmp_path])


def test_image_cleanup_preserves_basic_image_operations(tmp_path):
  shutil.copytree(Path(PIL.__file__).parent, tmp_path / "PIL")
  for libs in Path(PIL.__file__).parents[1].glob("pillow.libs"):
    shutil.copytree(libs, tmp_path / libs.name)
  env = dict(os.environ, PYTHONPATH=str(tmp_path))
  for args in [
    ["-c", "from PIL import ImageMath, _imagingmath"],
    [str(ROOT / "scripts/remove_imagemath.py"), "--image"],
    ["-c", """
from importlib.util import find_spec
from PIL import Image
assert find_spec('PIL.ImageMath') is None
assert find_spec('PIL._imagingmath') is None
assert Image.new('RGB', (2, 2)).convert('L').size == (2, 2)
"""],
  ]:
    subprocess.run([sys.executable, "-S", *args], env=env, cwd=tmp_path, check=True)


def test_all_python_images_strip_after_install():
  for filename in ("Dockerfile", "Dockerfile.rocm", "Dockerfile.knowledge-rocm-candidate", "Dockerfile.response-rocm"):
    stages = (ROOT / filename).read_text().split("\nFROM ")
    for stage in stages:
      if "pip install" in stage and "requirements-" in stage:
        assert stage.rfind("/tmp/remove_imagemath.py --image") > stage.rfind("pip install"), stage
