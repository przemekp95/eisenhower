from pathlib import Path
import json
import os
import shutil
import subprocess
import sys

import PIL
import pytest

from scripts import production_dependency_audit as audit


ROOT = Path(__file__).resolve().parents[1]
VERSION = "13.1.0.dev0"
SOURCE = "https://codeload.github.com/python-pillow/Pillow/tar.gz/f1d7ae17507a9131ee5f7599dd045a6ef4d40e08"
DIGEST = "df52016021bf423b62e56a09d5feb303d3ff429c320df4b2dbe7dff6bff25e05"


@pytest.mark.parametrize("role", ["classifier", "knowledge", "ingest", "knowledge-rocm"])
def test_all_pillow_consumers_pin_the_patched_upstream_source(role):
  text = audit.read_requirements_tree(ROOT / f"requirements-{role}.txt")
  assert f"Pillow @ {SOURCE}#sha256={DIGEST}" in text.splitlines()
  if role in ("classifier", "ingest"):
    assert audit.validate_requirements_policy(text)["pillow"] == ("Pillow", VERSION)


def test_pillow_findings_are_never_exempt():
  report = {"dependencies": [{"name": "Pillow", "version": "13.0.0", "vulns": [{
    "id": "CVE-2026-137940", "aliases": ["GHSA-rr9w-vmjp-9cg9"],
    "description": "ImageMath", "fix_versions": [],
  }]}]}
  with pytest.raises(audit.AuditPolicyError):
    audit.validate_audit_report(report, {"pillow": ("Pillow", "13.0.0")})


@pytest.mark.parametrize("change", ["none", "url", "hash", "version", "indirect", "missing", "duplicate"])
def test_source_provenance_must_match_pip_resolution(change):
  item = {
    "metadata": {"name": "Pillow", "version": VERSION},
    "is_direct": True,
    "download_info": {"url": SOURCE, "archive_info": {"hashes": {"sha256": DIGEST}}},
  }
  if change == "url":
    item["download_info"]["url"] += "-other"
  elif change == "hash":
    item["download_info"]["archive_info"]["hashes"]["sha256"] = "0"*64
  elif change == "version":
    item["metadata"]["version"] = "13.0.0"
  elif change == "indirect":
    item["is_direct"] = False
  report = {"install": [item] * {"missing": 0, "duplicate": 2}.get(change, 1)}
  if change == "none":
    audit.validate_pillow_source(report)
  else:
    with pytest.raises(audit.AuditPolicyError):
      audit.validate_pillow_source(report)


@pytest.mark.parametrize("change", ["none", "error", "missing", "version", "finding", "skip"])
def test_unpublished_pillow_requires_independent_osv_evidence(change, monkeypatch):
  record = {"name": "pillow", "version": VERSION, "vulns": []}
  if change == "version":
    record["version"] = "13.0.0"
  elif change == "finding":
    record["vulns"] = [{"id": "another-advisory"}]
  elif change == "skip":
    record = {"name": "pillow", "skip_reason": "not found"}
  def query(command):
    assert "osv" in command
    assert Path(command[command.index("-r")+1]).read_text().strip() == f"pillow=={VERSION}"
    return {"dependencies": [] if change == "missing" else [record]}, int(change == "error")
  monkeypatch.setattr(audit, "_run_json", query)
  report = {"dependencies": [{"name": "pillow", "skip_reason":
    f"Dependency not found on PyPI and could not be audited: pillow ({VERSION})"}]}
  if change == "none":
    assert audit.audit_pillow_with_osv(report)["dependencies"] == [record]
  else:
    with pytest.raises(audit.AuditPolicyError):
      audit.audit_pillow_with_osv(report)


@pytest.mark.parametrize("source", [
  "from PIL import ImageMath as math", "import PIL._imagingmath", "from PIL.ImageMath import eval",
  'importlib.import_module("PIL.ImageMath")',
])
def test_forbid_imagemath(source, tmp_path):
  (tmp_path / "example.py").write_text(source)
  with pytest.raises(audit.AuditPolicyError):
    audit.validate_exception_usage_boundaries([tmp_path])


@pytest.fixture
def image_environment(tmp_path):
  site = Path(PIL.__file__).parents[1]
  shutil.copytree(site / "PIL", tmp_path / "PIL")
  for libs in [*site.glob("pillow.libs"), *site.glob("pillow-*.dist-info")]:
    shutil.copytree(libs, tmp_path / libs.name)
  shutil.copyfile(ROOT / "requirements-pillow.txt", tmp_path / "requirements-pillow.txt")
  return dict(os.environ, PYTHONPATH=str(tmp_path))


@pytest.mark.parametrize("change", ["missing", "hash", "url"])
def test_image_rejects_unverified_installs(tmp_path, image_environment, change):
  origin = next(tmp_path.glob("pillow-*.dist-info/direct_url.json"))
  data = json.loads(origin.read_text())
  if change == "missing":
    origin.unlink()
  else:
    if change == "hash":
      data["archive_info"]["hashes"]["sha256"] = "0"*64
    else:
      data["url"] += "-other"
    origin.write_text(json.dumps(data))
  result = subprocess.run(
    [sys.executable, "-S", str(ROOT / "scripts/remove_imagemath.py"), "--image"],
    env=image_environment, cwd=tmp_path, check=False,
  )
  assert result.returncode != 0
  assert (tmp_path / "PIL/ImageMath.py").exists()


def test_image_cleanup_preserves_basic_image_operations(tmp_path, image_environment):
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
    subprocess.run([sys.executable, "-S", *args], env=image_environment, cwd=tmp_path, check=True)


@pytest.mark.parametrize("filename", ["Dockerfile", "Dockerfile.rocm", "Dockerfile.knowledge-rocm-candidate"])
def test_source_manifest_is_copied_before_dependency_install(filename):
  build = (ROOT / filename).read_text().split("pip install --target" if filename == "Dockerfile"
                                            else "pip install --no-cache-dir -r")[0]
  assert "requirements-pillow.txt" in build


def test_all_python_images_strip_after_install():
  for filename in ("Dockerfile", "Dockerfile.rocm", "Dockerfile.knowledge-rocm-candidate", "Dockerfile.response-rocm"):
    stages = (ROOT / filename).read_text().split("\nFROM ")
    for stage in stages:
      if "pip install" in stage and "requirements-" in stage:
        assert stage.rfind("/tmp/remove_imagemath.py --image") > stage.rfind("pip install"), stage
