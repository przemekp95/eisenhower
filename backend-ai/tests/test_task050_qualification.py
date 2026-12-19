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
  monkeypatch.setattr(cli, "formal_factory", object)
  # Review finding C2: the single-use claim registry must not leak between
  # tests or into the repository during the test suite.
  monkeypatch.setattr(cli, "CONSUMPTION_REGISTRY", tmp_path / "consumption-registry")


def measured_report():
  """A v4 decision-consistent report for CLI stubs (100 cases, no false accepts)."""
  result = report(no_answer=.98, p95=125)
  result["dataset_version"] = "v4-test"
  result["cases"] = [
    dict(case_id=f"{lang}-{i}", language=lang, expected_no_answer=i >= 20,
         actual_no_answer=i >= 20 or i == 0, relevant_document_ids=[] if i >= 20 else ["a", "b"],
         retrieved_document_ids=[] if i >= 20 or i == 0 else ["a", "b"], latency_ms=125)
    for lang in ("pl", "en") for i in range(50)
  ]
  return result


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
  # Review finding I7: fresh runs carry the v4 decision gates.
  return seed, dataset, path, cli.current_policy(policy)


def legacy_packet(tmp_path):
  """A legacy v3 packet, valid only for replay-style paths."""
  seed, dataset, path, policy = packet(tmp_path)
  policy = json.loads(json.dumps(policy))
  policy["schema_version"] = "task050-policy-v3"
  policy["global"]["no_answer_accuracy_min"] = 1
  del policy["global"]["false_accept_rate_max"]
  del policy["languages"]["complete_hit_min"]
  del policy["answers"]
  policy["latency"]["warm_p95_ms_max"] = 125.0
  del policy["latency"]["with_llm_p95_ms_max"]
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
  assert {c.dataset_version for c in result.cases} == {
    "task050-qualification-" + policy["schema_version"].removeprefix("task050-policy-")}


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
    return {"selected_candidate": candidate, "reports": {candidate: measured_report()}}

  monkeypatch.setattr(cli, "run_calibration", calibrate)
  assert cli.main() == 0
  assert len(runs) == 1
  args = runs[0]
  assert args["expected_policy_sha256"] == sha256(path.read_bytes()).hexdigest()
  assert args["schema_version"] == cli._dataset_version(policy)
  assert args["tokenizer_identity"]["analyzer"] == "morfeusz2"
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
  measured = measured_report()
  if failure.startswith("global."):
    # The v4 decision gate reads raw case decisions, not the summary metric.
    for row in measured["cases"]:
      if row["language"] == "en":
        row["actual_no_answer"] = False
        row["retrieved_document_ids"] = ["a", "b"]
  elif failure.startswith("safety."):
    measured["metrics"]["forbidden_hit_rate"] = 0.01
  elif failure.startswith("latency."):
    measured["metrics"]["latency_ms"]["p95"] = 250.01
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
                      lambda **kwargs: _stub_calibration_result())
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


def test_fresh_qualification_requires_the_morfeusz_analyzer(monkeypatch, tmp_path):
  # Review finding I5: the formal qualification path must refuse to run when
  # Morfeusz2 is unavailable instead of silently qualifying the regex fallback.
  from app.rag import hybrid

  seed, _dataset, path, policy = packet(tmp_path)
  policy_path = tmp_path / "policy.json"
  policy_path.write_text(json.dumps(policy))
  seed_path = tmp_path / "seed"
  seed_path.write_bytes(seed)
  monkeypatch.setattr(
    sys, "argv",
    ["qualify", "--seed-file", str(seed_path), "--policy", str(policy_path),
     "--questions", str(path), "--output", str(tmp_path / "report.json")],
  )
  monkeypatch.setattr(hybrid, "_MORPH_ANALYZER", False)
  with pytest.raises(RuntimeError, match="morfeusz"):
    cli.main()
  # A run that could not tokenize must not consume the packet.
  assert not (cli.CONSUMPTION_REGISTRY / f"{cli.packet_commitment(policy)}.json").exists()


def test_fresh_qualification_records_the_executed_tokenizer_identity(monkeypatch, tmp_path):
  # Review finding I5: the evidence must bind the tokenizer that actually
  # executed (package version, dictionary identity, tokenizer version and
  # agreement depth), so a different lexical implementation cannot pass as
  # the qualified morph-BM25 candidate.
  from app.rag.hybrid import RetrievalConfidencePolicy

  seed, _dataset, path, policy = packet(tmp_path)
  policy_path = tmp_path / "policy.json"
  policy_path.write_text(json.dumps(policy))
  seed_path = tmp_path / "seed"
  seed_path.write_bytes(seed)
  monkeypatch.setattr(
    sys, "argv",
    ["qualify", "--seed-file", str(seed_path), "--policy", str(policy_path),
     "--questions", str(path), "--output", str(tmp_path / "report.json")],
  )
  runs = []
  candidate, = policy["candidates"]

  def calibrate(**kwargs):
    runs.append(kwargs)
    return {"selected_candidate": candidate, "reports": {candidate: measured_report()}}

  monkeypatch.setattr(cli, "run_calibration", calibrate)
  assert cli.main() == 0
  identity = runs[0]["tokenizer_identity"]
  assert identity["analyzer"] == "morfeusz2"
  assert identity["package_version"]
  assert identity["dictionary_id"]
  assert identity["tokenizer_version"] == "morph-bm25-v2"
  assert identity["weak_lexical_agreement_k"] == RetrievalConfidencePolicy().weak_lexical_agreement_k


def test_fresh_run_rejects_legacy_v3_policy_without_v4_gates(tmp_path):
  # Review finding I7: a fresh qualification run must evaluate the v4 decision
  # gates. A newly constructed legacy v3 policy has no registered historical
  # commitment, so it cannot use the fresh path; only --replay may carry v3.
  seed, _dataset, path, policy = legacy_packet(tmp_path)
  policy_path = tmp_path / "policy.json"
  policy_path.write_text(json.dumps(policy))
  seed_path = tmp_path / "seed"
  seed_path.write_bytes(seed)
  monkeypatch = pytest.MonkeyPatch()
  try:
    monkeypatch.setattr(
      sys, "argv",
      ["qualify", "--seed-file", str(seed_path), "--policy", str(policy_path),
       "--questions", str(path), "--output", str(tmp_path / "report.json")],
    )
    with pytest.raises(ValueError, match=r"task050-policy-v4"):
      cli.main()
    # The rejected legacy policy must not consume the packet.
    assert not (cli.CONSUMPTION_REGISTRY / f"{cli.packet_commitment(policy)}.json").exists()
  finally:
    monkeypatch.undo()


def test_replay_still_accepts_the_registered_historical_v2_policy(tmp_path, monkeypatch):
  # Review finding I7: historical v3 evidence keeps its own replay mode, and
  # the registered historical v2 replay stays accepted and never consumes a
  # fresh packet.
  policy_path = Path(__file__).parents[1] / "evaluation/retrieval-task050-v1/policy-v2.json"
  monkeypatch.setattr(
    sys, "argv",
    ["qualify", "--seed-file", str(tmp_path / "seed"), "--policy", str(policy_path),
     "--output", str(tmp_path / "report.json"), "--replay"],
  )
  runs = []
  monkeypatch.setattr(cli, "run_calibration", lambda **kwargs: runs.append(kwargs))
  assert cli.main() == 0
  assert runs[0]["evidence_scope"] == "historical_replay_only"
  assert not cli.CONSUMPTION_REGISTRY.exists()


def _stub_calibration_result(selected="bge-m3-rrf-d1-l2-bge20-v9"):
  """A decision-consistent v4 result the absolute checks can consume."""
  return {"selected_candidate": selected,
          "reports": {selected: measured_report()}}


def _fresh_argv(seed, policy_path, output, *extra):
  return ["qualify", "--seed-file", str(seed), "--policy", str(policy_path), *extra,
          "--output", str(output)]


def _fresh_questions_argv(seed, policy_path, questions, output, *extra):
  return ["qualify", "--seed-file", str(seed), "--policy", str(policy_path),
          "--questions", str(questions), *extra, "--output", str(output)]


def test_fresh_run_refuses_a_repository_root_other_than_the_executed_checkout(tmp_path, monkeypatch):
  # Review finding I6: the runner imports application code from its own
  # project directory; a clean repository elsewhere must not supply the
  # recorded SHA for code executed from a different checkout.
  seed, _dataset, path, policy = packet(tmp_path)
  policy_path = tmp_path / "policy.json"
  policy_path.write_text(json.dumps(policy))
  seed_path = tmp_path / "seed"
  seed_path.write_bytes(seed)
  runs = []
  monkeypatch.setattr(cli, "run_calibration", lambda **kwargs: runs.append(kwargs))
  monkeypatch.setattr(sys, "argv", _fresh_questions_argv(
    seed_path, policy_path, path, tmp_path / "report.json",
    "--repository-root", str(tmp_path)))
  with pytest.raises(ValueError, match="repository-root"):
    cli.main()
  assert not runs
  assert not cli.CONSUMPTION_REGISTRY.exists()


def test_fresh_run_refuses_an_unregistered_model_override(tmp_path, monkeypatch):
  # Review finding I6: the candidate keeps its BGE-M3 identity and version
  # label; an arbitrary model override under that label would qualify a
  # different embedding model than the committed candidate.
  seed, _dataset, path, policy = packet(tmp_path)
  policy_path = tmp_path / "policy.json"
  policy_path.write_text(json.dumps(policy))
  seed_path = tmp_path / "seed"
  seed_path.write_bytes(seed)
  runs = []
  monkeypatch.setattr(cli, "run_calibration", lambda **kwargs: runs.append(kwargs))
  monkeypatch.setattr(sys, "argv", _fresh_questions_argv(
    seed_path, policy_path, path, tmp_path / "report.json",
    "--model-name", "BAAI/bge-small-en-v1.5",
    "--model-revision", "0" * 40))
  with pytest.raises(ValueError, match="model"):
    cli.main()
  assert not runs
  assert not cli.CONSUMPTION_REGISTRY.exists()


def test_replay_run_does_not_claim_fresh_consumption(tmp_path, monkeypatch):
  # Review finding I6/I7: a completed historical replay keeps its own scope
  # and must never create a fresh consumption claim.
  policy_path = Path(__file__).parents[1] / "evaluation/retrieval-task050-v1/policy-v2.json"
  runs = []
  monkeypatch.setattr(cli, "run_calibration", lambda **kwargs: runs.append(kwargs))
  monkeypatch.setattr(sys, "argv", _fresh_argv(
    tmp_path / "seed", policy_path, tmp_path / "report.json", "--replay"))
  assert cli.main() == 0
  assert runs[0]["evidence_scope"] == "historical_replay_only"
  assert not cli.CONSUMPTION_REGISTRY.exists()


def test_global_consumption_registry_can_be_shared_across_checkouts(tmp_path, monkeypatch):
  # Review finding I2: the single-use claim must be enforceable across
  # checkouts. One durable registry path shared by two runners must let
  # exactly one of them claim a packet commitment.
  seed, _dataset, path, policy = packet(tmp_path)
  registry = tmp_path / "shared" / "consumption"
  commitment = cli.packet_commitment(policy)
  assert cli.claim_packet_consumption(registry, commitment, "checkout-a/report.json") is True
  assert cli.claim_packet_consumption(registry, commitment, "checkout-b/report.json") is False
  record = json.loads((registry / f"{commitment}.json").read_text())
  assert record["output"] == "checkout-a/report.json"


def test_fresh_run_honours_the_global_consumption_registry_override(tmp_path, monkeypatch):
  # Review finding I2: --consumption-registry binds a formal run to one
  # durable registry; a second run from another checkout pointing at the same
  # registry must be refused after the first claimed the packet.
  seed, _dataset, path, policy = packet(tmp_path)
  policy_path = tmp_path / "policy.json"
  policy_path.write_text(json.dumps(policy))
  seed_path = tmp_path / "seed"
  seed_path.write_bytes(seed)
  registry = tmp_path / "durable" / "registry"
  monkeypatch.setattr(cli, "run_calibration",
                      lambda **kwargs: _stub_calibration_result())
  argv = _fresh_questions_argv(seed_path, policy_path, path, tmp_path / "report.json",
                               "--consumption-registry", str(registry))
  monkeypatch.setattr(sys, "argv", argv)
  try:
    cli.main()
  except (KeyError, ValueError):
    pass  # stub calibration lacks reports; the claim must still persist
  assert (registry / f"{cli.packet_commitment(policy)}.json").exists()
  monkeypatch.setattr(sys, "argv", [*argv[:-2], "--output", str(tmp_path / "report-2.json"),
                                    "--consumption-registry", str(registry)])
  with pytest.raises(ValueError, match="already consumed"):
    cli.main()


def test_consumption_registry_override_is_recorded_in_the_claim(tmp_path, monkeypatch):
  # The durable registry location must be discoverable from the claim record
  # itself, so an auditor can tell which registry enforced the single use.
  assert cli.claim_packet_consumption(
    tmp_path / "reg", "b" * 64, "report.json", durable=True) is True
  record = json.loads((tmp_path / "reg" / f"{'b' * 64}.json").read_text())
  assert record["durable_registry"] is True


def test_concurrent_claims_race_with_exactly_one_winner(tmp_path):
  # Review finding M3: the previous test only claimed sequentially, which an
  # O_EXCL implementation trivially passes. Race many real threads at the same
  # commitment; the atomic create must still yield exactly one winner and one
  # durable record, proving serialization under genuine concurrency.
  import threading

  registry = tmp_path / "registry"
  commitment = "b" * 64
  barrier = threading.Barrier(16)
  results = []
  lock = threading.Lock()

  def claim(index):
    barrier.wait()  # release all threads simultaneously
    outcome = cli.claim_packet_consumption(registry, commitment, f"report-{index}")
    with lock:
      results.append(outcome)

  threads = [threading.Thread(target=claim, args=(index,)) for index in range(16)]
  for thread in threads:
    thread.start()
  for thread in threads:
    thread.join()

  assert sorted(results) == [False] * 15 + [True]
  records = list(registry.glob(f"{commitment}.json"))
  assert len(records) == 1
