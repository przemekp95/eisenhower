"""The offline builder must never update a live pointer or create its own approval."""
from hashlib import sha256
from pathlib import Path
import json
import subprocess
import sys

import pytest

from scripts import prepare_hybrid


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


def run_builder(monkeypatch, output, *options):
  monkeypatch.setattr(sys, "argv", ["prepare_hybrid", str(output), *map(str, options)])
  monkeypatch.setenv("HF_HUB_OFFLINE", "1")
  prepare_hybrid.main()


def test_training_snapshot_is_complete_and_preserves_groups(tmp_path, monkeypatch):
  rows = [
    dict(text="Check the status", quadrant=2, language="en", semantic_group_id="pair"),
    dict(text="Sprawdź status", quadrant=2, language="pl", semantic_group_id="pair"),
  ]
  snapshot = tmp_path / "training.json"
  snapshot.write_text(json.dumps(rows))
  received = []

  class Trainer:
    def __init__(self, settings, encoder):
      assert settings.local_model_evaluation_profile == "development"

    def train(self, records):
      received.extend(records)
      return {"quality_gate": {"gate": {"passed": True}}}

  monkeypatch.setattr(prepare_hybrid, "export_encoder", lambda *_: None)
  monkeypatch.setattr(prepare_hybrid, "OnnxMiniLM", lambda *_: None)
  monkeypatch.setattr(prepare_hybrid, "LocalMiniLMClassifier", Trainer)
  run_builder(monkeypatch, tmp_path / "new", "--training-snapshot", snapshot,
              "--training-sha256", sha256(snapshot.read_bytes()).hexdigest())
  assert received == rows


@pytest.mark.parametrize("problem", ["no-file", "no-pin", "changed", "pending", "duplicate", "unapproved"])
def test_snapshot_validation_precedes_export(tmp_path, monkeypatch, capsys, problem):
  snapshot = tmp_path / "training.json"
  output = tmp_path / "new"
  row = dict(text="Review draft", quadrant=2, language="en")
  if problem == "pending":
    row["training_status"] = "pending_review"
  snapshot.write_text(json.dumps([row] * (2 if problem == "duplicate" else 1)))
  options = [] if problem == "no-file" else ["--training-snapshot", snapshot]
  if problem != "no-pin":
    options.extend(["--training-sha256", sha256(snapshot.read_bytes()).hexdigest()])
  if problem == "changed":
    snapshot.write_bytes(snapshot.read_bytes() + b"\n")
  if problem == "unapproved":
    evidence = Path(__file__).resolve().parents[1] / "data/evaluation_v1.json"
    options.extend(["--approved-evaluation", evidence, "--sha256", sha256(evidence.read_bytes()).hexdigest()])
  monkeypatch.setattr(prepare_hybrid, "export_encoder", lambda *_: pytest.fail("unexpected export"))
  with pytest.raises(SystemExit) as exc:
    run_builder(monkeypatch, output, *options)
  assert exc.value.code == 2
  expected = {
    "no-file": "Provide both", "no-pin": "Provide both", "changed": "Training digest mismatch",
    "unapproved": "Independent annotation evidence",
  }.get(problem, "Invalid, duplicate, pending or conflicting")
  assert expected in capsys.readouterr().err
  assert not output.exists()
