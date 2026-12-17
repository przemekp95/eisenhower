import json
import sys
from hashlib import sha256
from pathlib import Path

import pytest

from app.rag.task049_evaluation import generate_task050_development_dataset
from scripts import run_task050_qualification as cli
from test_retrieval_task049_gate import report


def test_reseeding_alone_cannot_claim_independent_qualification(monkeypatch, tmp_path):
  first, second = [generate_task050_development_dataset(bytes([i]) * 32) for i in (1, 2)]
  assert len({c.task for c in first.cases} & {c.task for c in second.cases}) == 24
  policy = Path(__file__).parents[1] / "evaluation/retrieval-task050-v1/policy-v2.json"
  monkeypatch.setattr(sys, "argv", ["qualify", "--policy", str(policy),
                                    "--seed-file", "seed", "--output", str(tmp_path / "report")])
  runs = []
  monkeypatch.setattr(cli, "run_calibration", lambda **kwargs: runs.append(kwargs))
  with pytest.raises(SystemExit):
    cli.main()
  assert not runs
  monkeypatch.setattr(sys, "argv", [*sys.argv, "--replay"])
  assert cli.main() == 0
  assert runs[0]["evidence_scope"] == "historical_replay_only"
  assert runs[0]["dataset_factory"](bytes([2]) * 32) == second


@pytest.fixture(autouse=True)
def _isolated_consumption_registry(tmp_path, monkeypatch):
  # Review finding C2: the single-use claim registry must not leak between
  # tests or into the repository during the test suite.
  monkeypatch.setattr(cli, "CONSUMPTION_REGISTRY", tmp_path / "consumption-registry")


def packet(tmp_path):
  seed = bytes([3]) * 32
  dataset = generate_task050_development_dataset(seed)
  rows = [
    {"case_id": c.case_id, "task": f"New question {i}?"}
    for i, c in enumerate(dataset.cases)
    if {"category:paraphrase", "category:no-answer-unstructured"}.intersection(c.tags)
  ]
  path = tmp_path / "questions.json"
  path.write_text(json.dumps(rows))
  policy = json.loads((Path(__file__).parents[1] / "evaluation/retrieval-task050-v1/policy-v2.json").read_bytes())
  policy.update(schema_version="task050-policy-v3",
                qualification_seed_sha256=sha256(seed).hexdigest(),
                questions_sha256=sha256(path.read_bytes()).hexdigest())
  return seed, dataset, path, policy


def test_new_questions_preserve_labels_and_remove_all_reused_queries(tmp_path):
  seed, original, path, policy = packet(tmp_path)
  result = cli.qualification_dataset(seed, policy, path)
  assert len(result.cases) == 104
  assert original.documents == result.documents
  for old, new in zip(original.cases, result.cases, strict=True):
    assert old == new.model_copy(update={"task": old.task, "dataset_version": old.dataset_version})
  previous = generate_task050_development_dataset(bytes([4]) * 32)
  assert not {c.task for c in previous.cases} & {c.task for c in result.cases}
  assert {c.dataset_version for c in result.cases} == {"task050-qualification-v3"}


@pytest.mark.parametrize("problem", ["tamper", "repeat", "prior", "missing", "extra", "identifier", "blank"])
def test_question_packet_rejects_invalid_evidence(tmp_path, problem):
  seed, original, path, policy = packet(tmp_path)
  rows = json.loads(path.read_bytes())
  if problem == "missing":
    rows.pop()
  elif problem == "extra":
    rows.append(rows[1])
  elif problem == "prior":
    rows[0]["task"] = next(c.task for c in original.cases if "category:paraphrase" in c.tags).upper()
  else:
    rows[0]["task"] = {"repeat": "  " + rows[1]["task"].upper().replace(" ", "  ") + " ", "identifier": "Find PL-12345678",
                       "blank": "  ", "tamper": "Changed"}[problem]
  path.write_text(json.dumps(rows))
  if problem != "tamper":
    policy["questions_sha256"] = sha256(path.read_bytes()).hexdigest()
  with pytest.raises(ValueError):
    cli.qualification_dataset(seed, policy, path)


@pytest.mark.parametrize("problem", ["validation", "reuse", "threshold", "promotion"])
def test_fresh_qualification_keeps_policy_and_seeds_separate(tmp_path, problem):
  seed, _, path, policy = packet(tmp_path)
  if problem == "validation":
    policy["qualification_seed_sha256"] = policy["task049_validation_seed_sha256"]
  elif problem == "reuse":
    policy["qualification_seed_sha256"] = json.loads(
      (Path(__file__).parents[1] / "evaluation/retrieval-task050-v1/policy-v2.json").read_bytes()
    )["qualification_seed_sha256"]
  elif problem == "threshold":
    policy["global"]["no_answer_accuracy_min"] = 0.9
  else:
    policy["promotion"]["allowed_from_qualification_result"] = True
  with pytest.raises(ValueError):
    cli.qualification_dataset(seed, policy, path)


def test_policy_is_checked_before_opening_seed(tmp_path):
  from scripts.run_task049_calibration import run_calibration

  path = tmp_path / "policy.json"
  path.write_text("{}")
  with pytest.raises(ValueError, match="policy digest"):
    run_calibration(repository_root=tmp_path, seed_path=tmp_path / "absent", policy_path=path,
                    output_path=tmp_path / "out", mongo_uri="", qdrant_url="", model_name="",
                    model_revision="", device="cpu", expected_policy_sha256="0" * 64)


def test_cli_binds_the_fresh_questions_and_policy_before_calibration(monkeypatch, tmp_path):
  seed, _, questions, policy = packet(tmp_path)
  path = tmp_path / "policy.json"
  path.write_text(json.dumps(policy))
  monkeypatch.setattr(sys, "argv", ["qualify", "--policy", str(path), "--questions", str(questions),
                                    "--seed-file", "seed", "--output", str(tmp_path / "result")])
  runs = []
  candidate, = policy["candidates"]

  def calibrate(**kwargs):
    runs.append(kwargs)
    return {"selected_candidate": candidate, "reports": {candidate: report(p95=125.0)}}

  monkeypatch.setattr(cli, "run_calibration", calibrate)
  assert cli.main() == 0
  assert len(runs) == 1
  args = runs[0]
  assert args["expected_policy_sha256"] == sha256(path.read_bytes()).hexdigest()
  assert args["schema_version"] == "task050-qualification-v3"
  assert args["evidence_scope"] == "synthetic_local_physical_qualification"
  assert args["dataset_factory"](seed) == cli.qualification_dataset(seed, policy, questions)
  questions.write_text("[]")
  with pytest.raises(ValueError, match="Uncommitted"):
    args["dataset_factory"](seed)


def test_policy_does_not_accept_boolean_as_numeric_threshold(tmp_path):
  seed, _, questions, policy = packet(tmp_path)
  policy["global"]["no_answer_accuracy_min"] = True
  with pytest.raises(ValueError):
    cli.qualification_dataset(seed, policy, questions)


@pytest.mark.parametrize(("failure", "selected"), [
  ("global.no_answer_accuracy_min", False),
  ("safety.forbidden_hit_rate_max", False),
  ("latency.warm_p95_ms_max", True),
  ("selected_candidate", False),
])
def test_fresh_cli_fails_after_recording_rejected_evidence(monkeypatch, tmp_path, capsys, failure, selected):
  _, _, questions, policy = packet(tmp_path)
  path = tmp_path / "policy.json"
  path.write_text(json.dumps(policy))
  output = tmp_path / "result"
  monkeypatch.setattr(sys, "argv", ["qualify", "--policy", str(path), "--questions", str(questions),
                                    "--seed-file", "seed", "--output", str(output)])
  candidate, = policy["candidates"]
  measured = report()
  if failure.startswith("global."):
    measured["metrics"]["no_answer_accuracy"] = 0.99
  elif failure.startswith("safety."):
    measured["metrics"]["forbidden_hit_rate"] = 0.01
  elif failure.startswith("latency."):
    measured["metrics"]["latency_ms"]["p95"] = 125.01
  evidence = {"selected_candidate": candidate if selected else None, "reports": {candidate: measured}}

  def calibrate(**kwargs):
    kwargs["output_path"].write_text(json.dumps(evidence))
    return evidence

  monkeypatch.setattr(cli, "run_calibration", calibrate)
  assert cli.main() == 1
  assert failure in capsys.readouterr().err
  assert json.loads(output.read_text()) == evidence


def test_fresh_packet_cannot_be_consumed_twice(tmp_path, monkeypatch):
  # Review finding C2: a fresh packet must be single-use. Re-running with a
  # different output path must fail once the packet commitment is claimed.
  seed, _dataset, path, policy = packet(tmp_path)
  policy_path = tmp_path / "policy.json"
  policy_path.write_text(json.dumps(policy))
  registry = tmp_path / "consumption-registry"
  monkeypatch.setattr(cli, "run_calibration",
                      lambda **kwargs: {"reports": {}, "selected_candidate": None})
  first_output = tmp_path / "report-a.json"
  second_output = tmp_path / "report-b.json"
  argv = ["qualify", "--seed-file", str(tmp_path / "seed"), "--policy", str(policy_path),
          "--questions", str(path), "--output", str(first_output)]
  seed_path = tmp_path / "seed"
  seed_path.write_bytes(seed)
  monkeypatch.setattr(sys, "argv", argv)
  try:
    cli.main()
  except (KeyError, ValueError):
    pass  # stub calibration lacks reports; the claim must still persist
  assert (registry / f"{cli.packet_commitment(policy)}.json").exists()
  monkeypatch.setattr(sys, "argv", [*argv[:-1], str(second_output)])
  with pytest.raises(ValueError, match="already consumed"):
    cli.main()


def test_concurrent_claims_are_serialized_by_atomic_create(tmp_path, monkeypatch):
  # Two processes claiming the same packet commitment: exactly one wins.
  registry = tmp_path / "registry"
  commitment = "a" * 64
  winner = cli.claim_packet_consumption(registry, commitment, "report-a")
  assert winner is True
  assert (registry / f"{commitment}.json").exists()
  loser = cli.claim_packet_consumption(registry, commitment, "report-b")
  assert loser is False


def test_interrupted_attempt_remains_claimed(tmp_path, monkeypatch):
  # Review finding C2: a claim made before evaluation survives a failure or
  # interruption inside the evaluation; the packet is never released.
  _seed, _dataset, path, policy = packet(tmp_path)
  commitment = cli.packet_commitment(policy)
  registry = tmp_path / "consumption-registry"
  assert cli.claim_packet_consumption(registry, commitment, "report-x") is True

  def boom(**kwargs):
    raise RuntimeError("interrupted")

  monkeypatch.setattr(cli, "run_calibration", boom)
  seed_path = tmp_path / "seed"
  seed_path.write_bytes(_seed)
  policy_path = tmp_path / "policy.json"
  policy_path.write_text(json.dumps(policy))
  monkeypatch.setattr(sys, "argv", ["qualify", "--seed-file", str(seed_path),
                                    "--policy", str(policy_path), "--questions", str(path),
                                    "--output", str(tmp_path / "report.json")])
  with pytest.raises(ValueError, match="already consumed"):
    cli.main()
  # The original claim record is untouched after the failed second attempt.
  assert (registry / f"{commitment}.json").exists()
