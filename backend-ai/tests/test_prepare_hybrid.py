"""The offline builder must never update a live pointer or create its own approval."""
from hashlib import sha256
from pathlib import Path
import subprocess
import sys


def test_builder_preserves_existing_directory_and_rejects_fake_evidence(tmp_path):
  root = Path(__file__).resolve().parents[1]
  command = [sys.executable, "-m", "scripts.prepare_hybrid"]
  marker = tmp_path / "local_minilm_current.json"
  marker.write_text("unchanged")
  existing = subprocess.run([*command, str(tmp_path)], cwd=root, capture_output=True, text=True, check=False)
  assert existing.returncode and "must not exist" in existing.stderr
  assert marker.read_text() == "unchanged"
  output = tmp_path / "fresh"
  rejected = subprocess.run(
    [*command, str(output), "--approved-evaluation", "data/evaluation_v1.json", "--sha256", "0" * 64],
    cwd=root, capture_output=True, text=True, check=False,
  )
  assert rejected.returncode and "digest mismatch" in rejected.stderr
  assert not output.exists()

  digest = sha256((root / "data/evaluation_v1.json").read_bytes()).hexdigest()
  unapproved = subprocess.run(
    [*command, str(output), "--approved-evaluation", "data/evaluation_v1.json", "--sha256", digest],
    cwd=root, capture_output=True, text=True, check=False,
  )
  assert unapproved.returncode and "Independent annotation evidence" in unapproved.stderr
  assert not output.exists()
