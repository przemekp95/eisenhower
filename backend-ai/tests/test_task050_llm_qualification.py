"""LLM-inclusive TASK-050 qualification runner: paired retrieval+LLM evidence.

The formal qualification so far measured retrieval only. These tests drive a
runner that additionally invokes a private LLM verifier per case, records
per-case retrieval latencies (``retrieval_latencies_ms``) and a
``semantic_verifier`` identity, and applies both stage budgets: retrieval
warm-p95 <= 175 ms and LLM-inclusive warm-p95 <= 3000 ms.
"""
import json
import sys
from hashlib import sha256
from functools import partial
from pathlib import Path

import pytest

from app.rag.errors import GenerationProviderUnavailable
from app.rag.golden import GoldenCase
from app.rag.retrieval_policy import retrieval_stage_p95
from app.rag.task049_evaluation import generate_task050_development_dataset
from scripts import run_task050_qualification as qual
from scripts import run_task050_llm_qualification as cli
from test_retrieval_task049_gate import report as gate_report


def measured_report():
  """A v4 decision-consistent retrieval report for CLI stubs (100 cases)."""
  result = gate_report(no_answer=.98, p95=125)
  result["dataset_version"] = "v4-test"
  result["cases"] = [
    dict(case_id=f"{lang}-{i}", language=lang, expected_no_answer=i >= 20,
         actual_no_answer=i >= 20 or i == 0, relevant_document_ids=[] if i >= 20 else ["a", "b"],
         retrieved_document_ids=[] if i >= 20 or i == 0 else ["a", "b"], latency_ms=125,
         allowed_citation_ids=[], actual_citation_ids=[], grounded=False, split="dev",
         result_mode="no_answer" if i >= 20 or i == 0 else "rag")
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
  policy = json.loads(
    (qual.PROJECT_ROOT / "evaluation/retrieval-task050-v1/policy-v2.json").read_bytes())
  policy.update(schema_version="task050-policy-v3",
                qualification_seed_sha256=sha256(seed).hexdigest(),
                questions_sha256=sha256(path.read_bytes()).hexdigest())
  return seed, dataset, path, qual.current_policy(policy)


@pytest.fixture(autouse=True)
def _isolated_consumption_registry(tmp_path, monkeypatch):
  monkeypatch.setattr(cli.qual, "CONSUMPTION_REGISTRY", tmp_path / "consumption-registry")


class FakeGenerator:
  """Deterministic LLM stand-in with configurable identity and availability."""

  def __init__(self, *, answered=True, calls=None, model_id="fake-llm",
               model_revision="rev1", fail=False):
    self.answered = answered
    self.calls = calls if calls is not None else []
    self.identities = []
    self.model_id = model_id
    self.model_revision = model_revision
    self.fail = fail

  def answer(self, request):
    self.calls.append(request)
    if self.fail:
      raise GenerationProviderUnavailable("inference unavailable", reason="test")
    from app.generation.models import (KnowledgeAnswerClaim, KnowledgeAnswerOutput,
                                       KnowledgeAnswerResult)
    self.identities.append((self.model_id, self.model_revision))
    if self.answered:
      output = KnowledgeAnswerOutput(
        status="answered", answer="ok",
        claims=[KnowledgeAnswerClaim(statement="ok", citation_ids=["c1"])],
        citations=["c1"], no_answer_reason="none")
    else:
      output = KnowledgeAnswerOutput(
        status="insufficient_evidence", answer=None, claims=[], citations=[],
        no_answer_reason="insufficient_context")
    return KnowledgeAnswerResult(
      output=output, execution_id="a" * 64, prompt_id="knowledge-answer",
      prompt_version="1.0.0", language=request.language, model_id=self.model_id,
      model_revision=self.model_revision, schema_version="1.0.0", input_tokens=10)


class FixedClock:
  """Advances by a fixed step per call so timings are deterministic."""

  def __init__(self, step=0.001):
    self.now = 0.0
    self.step = step

  def __call__(self):
    value = self.now
    self.now += self.step
    return value


def make_cases(n=8):
  return [
    GoldenCase(dataset_version="v4-test", case_id=f"case-{i}", tenant_id="t", user_id="u",
               language="pl" if i % 2 else "en", task=f"Pytanie {i}?",
               answerability="answerable" if i % 4 < 2 else "no_answer",
               relevant_document_ids=[] if i % 4 >= 2 else ["doc"],
               tags=["category:positive" if i % 4 < 2 else "category:negative"])
    for i in range(n)
  ]


def run_llm_phase(cases, generator, *, retrieval_ms, total_ms, clock=None):
  """Expand scalar budget inputs into per-case latency dicts."""
  retrieval = ({case.case_id: retrieval_ms for case in cases}
               if isinstance(retrieval_ms, (int, float)) else retrieval_ms)
  total = ({case.case_id: total_ms for case in cases}
           if isinstance(total_ms, (int, float)) else total_ms)
  return cli.run_llm_verification_phase(
    cases, generator, retrieval_ms=retrieval, total_ms=total,
    clock=clock or FixedClock(),
  )


def test_phase_invokes_generator_once_per_case_and_binds_identity():
  cases = make_cases(6)
  generator = FakeGenerator()
  phase = run_llm_phase(cases, generator, retrieval_ms=100, total_ms=150)
  assert len(generator.calls) == len(cases)
  assert phase["semantic_verifier"] == {"kind": "llm", "model": "fake-llm@rev1"}
  assert set(phase["retrieval_latencies_ms"]) == {c.case_id for c in cases}
  assert set(phase["total_latencies_ms"]) == {c.case_id for c in cases}


class DriftingGenerator(FakeGenerator):
  """Changes its model identity between two calls."""

  def answer(self, request):
    result = super().answer(request)
    self.model_id = "drifted-model"
    return result


def test_phase_rejects_generator_with_drifted_model_identity():
  cases = make_cases(2)
  generator = DriftingGenerator()
  with pytest.raises(ValueError, match="model identity"):
    run_llm_phase(cases, generator, retrieval_ms=100, total_ms=150)


def test_phase_rejects_provider_unavailable():
  cases = make_cases(2)
  with pytest.raises(GenerationProviderUnavailable):
    run_llm_phase(cases, FakeGenerator(fail=True), retrieval_ms=100, total_ms=150)


def test_phase_rejects_empty_corpus():
  with pytest.raises(ValueError, match="cases"):
    run_llm_phase([], FakeGenerator(), retrieval_ms=100, total_ms=150)


CANDIDATE_ID = "bge-m3-dbsf-d2-l1-confidence-id-v2"


def _llm_run(retrieval=100.0, total=150.0):
  """Build a calibration result shaped like run_calibration output."""
  result = {"selected_candidate": CANDIDATE_ID,
            "reports": {CANDIDATE_ID: measured_report()}}
  report = result["reports"][CANDIDATE_ID]
  report["retrieval_latencies_ms"] = {
    row["case_id"]: retrieval for row in report["cases"]}
  for row in report["cases"]:
    row["latency_ms"] = total
  from app.rag.evaluation import EvaluationCaseResult, evaluate_results
  report["metrics"] = evaluate_results(
    [EvaluationCaseResult.model_validate(row) for row in report["cases"]], k=5)
  report["semantic_verifier"] = {"kind": "llm", "model": "fake-llm@rev1"}
  return result


def test_checks_report_both_stage_gates():
  import pathlib
  tmp = pathlib.Path(str(__import__("tempfile").mkdtemp()))
  _, _, questions, policy = packet(tmp)
  result = _llm_run(retrieval=100.0, total=150.0)
  checks = cli.qualification_checks(result, policy)
  assert checks["latency.retrieval_p95_ms_max"] is True
  assert checks["latency.warm_p95_ms_max"] is True
  assert checks["selected_candidate"] is True


def test_checks_fail_when_retrieval_stage_exceeds_gate():
  import pathlib
  tmp = pathlib.Path(str(__import__("tempfile").mkdtemp()))
  _, _, questions, policy = packet(tmp)
  result = _llm_run(retrieval=176.0, total=200.0)
  checks = cli.qualification_checks(result, policy)
  assert checks["latency.retrieval_p95_ms_max"] is False
  assert checks["latency.warm_p95_ms_max"] is True


def test_checks_fail_when_llm_inclusive_p95_exceeds_gate():
  import pathlib
  tmp = pathlib.Path(str(__import__("tempfile").mkdtemp()))
  _, _, questions, policy = packet(tmp)
  result = _llm_run(retrieval=100.0, total=cli.QUALIFICATION_WITH_LLM_P95_MS_MAX + 1)
  checks = cli.qualification_checks(result, policy)
  assert checks["latency.retrieval_p95_ms_max"] is True
  assert checks["latency.warm_p95_ms_max"] is False


def test_checks_refuse_report_without_paired_evidence():
  import pathlib
  tmp = pathlib.Path(str(__import__("tempfile").mkdtemp()))
  _, _, questions, policy = packet(tmp)
  result = _llm_run(retrieval=100.0, total=150.0)
  result["reports"][CANDIDATE_ID].pop("retrieval_latencies_ms")
  with pytest.raises(ValueError, match="paired"):
    cli.qualification_checks(result, policy)


def test_cli_binds_calibration_with_verifier_and_durable_claim(monkeypatch, tmp_path):
  seed, _, questions, policy = packet(tmp_path)
  path = tmp_path / "policy.json"
  path.write_text(json.dumps(policy))
  registry = tmp_path / "registry"
  monkeypatch.setattr(sys, "argv", [
    "qualify-llm", "--policy", str(path), "--questions", str(questions),
    "--seed-file", "seed", "--output", str(tmp_path / "result"),
    "--verifier-model", f"{cli.FROZEN_VERIFIER_MODEL}@{cli.FROZEN_VERIFIER_REVISION}", "--consumption-registry", str(registry),
  ])
  runs = []

  def calibrate(**kwargs):
    runs.append(kwargs)
    result = _llm_run(retrieval=100.0, total=150.0)
    kwargs["output_path"].write_text(json.dumps(result))
    return result

  monkeypatch.setattr(cli.qual, "run_calibration", calibrate)
  assert cli.main() == 0
  assert len(runs) == 1
  args = runs[0]
  assert args["verifier_model"] == f"{cli.FROZEN_VERIFIER_MODEL}@{cli.FROZEN_VERIFIER_REVISION}"
  assert args["dataset_factory"](seed) == qual.qualification_dataset(seed, policy, questions)
  # The factory travels together with the verifier identity so run_calibration's
  # pairing guard never trips on a partially wired LLM-inclusive run.
  factory = args["verification_generator_factory"]
  assert factory is not None and callable(factory)
  assert isinstance(factory, partial) and factory.func is cli.build_generator
  bound = factory.args[0]
  assert bound.base_url == "http://127.0.0.1:8000/v1"
  assert bound.verifier_model == f"{cli.FROZEN_VERIFIER_MODEL}@{cli.FROZEN_VERIFIER_REVISION}"
  # The factory is lazy: it is only constructed inside the paired phase, so
  # calling the wiring itself must not need a live endpoint here.
  claim = json.loads((registry / f"{qual.packet_commitment(policy)}.json").read_text())
  assert claim["durable_registry"] is True


def test_cli_refuses_unregistered_verifier_model(monkeypatch, tmp_path):
  seed, _, questions, policy = packet(tmp_path)
  path = tmp_path / "policy.json"
  path.write_text(json.dumps(policy))
  registry = tmp_path / "registry"
  monkeypatch.setattr(sys, "argv", [
    "qualify-llm", "--policy", str(path), "--questions", str(questions),
    "--seed-file", "seed", "--output", str(tmp_path / "result"),
    "--verifier-model", "random-model", "--consumption-registry", str(registry),
  ])
  assert cli.main() != 0
  # Refusal must not consume the packet: no claim record may exist.
  assert not list(registry.glob("*.json"))


def test_cli_rejects_missing_verifier_model(monkeypatch, tmp_path):
  seed, _, questions, policy = packet(tmp_path)
  path = tmp_path / "policy.json"
  path.write_text(json.dumps(policy))
  monkeypatch.setattr(sys, "argv", [
    "qualify-llm", "--policy", str(path), "--questions", str(questions),
    "--seed-file", "seed", "--output", str(tmp_path / "result"),
  ])
  with pytest.raises(SystemExit):
    cli.main()


def test_checks_require_the_selected_candidate_report():
  """Guard: a candidate other than the qualified one must not pass via checks."""
  import pathlib
  tmp = pathlib.Path(str(__import__("tempfile").mkdtemp()))
  _, _, questions, policy = packet(tmp)
  result = _llm_run(retrieval=100.0, total=150.0)
  result["selected_candidate"] = "other"
  checks = cli.qualification_checks(result, policy)
  assert checks["selected_candidate"] is False


def test_cli_reports_failure_after_evidence_written(monkeypatch, tmp_path):
  """Guard: a failing run exits 1 but still writes the evidence file."""
  seed, _, questions, policy = packet(tmp_path)
  path = tmp_path / "policy.json"
  path.write_text(json.dumps(policy))
  registry = tmp_path / "registry"
  monkeypatch.setattr(sys, "argv", [
    "qualify-llm", "--policy", str(path), "--questions", str(questions),
    "--seed-file", "seed", "--output", str(tmp_path / "result"),
    "--verifier-model", f"{cli.FROZEN_VERIFIER_MODEL}@{cli.FROZEN_VERIFIER_REVISION}", "--consumption-registry", str(registry),
  ])

  def calibrate(**kwargs):
    result = _llm_run(retrieval=100.0, total=cli.QUALIFICATION_WITH_LLM_P95_MS_MAX + 1)  # LLM-inclusive budget breach
    kwargs["output_path"].write_text(json.dumps(result))
    return result

  monkeypatch.setattr(cli.qual, "run_calibration", calibrate)
  assert cli.main() == 1
  assert (tmp_path / "result").exists()


# ---------------------------------------------------------------------------
# Production wiring: paired measurement inside the calibration run
# ---------------------------------------------------------------------------

class FakeRetriever:
  """Returns fixed hits and records the queries it served."""

  def __init__(self, hits):
    self.hits = hits
    self.queries = []

  def retrieve(self, query):
    self.queries.append(query)
    return self.hits


def _hit(document_id="doc-1"):
  from app.rag.models import RetrievalHit
  return RetrievalHit(
    chunk_id=f"{document_id}-c1", document_id=document_id, text="treść",
    score=0.9, source_uri="file:///doc", title="Doc", tenant_id="t",
    embedding_version="bge-m3-v1", content_version="v1")


def test_pair_retrieval_and_answer_measures_both_stages_once_per_case():
  from app.rag.llm_verification import pair_retrieval_and_answer
  cases = make_cases(4)
  generator = FakeGenerator()
  paired = pair_retrieval_and_answer(
    cases, FakeRetriever([_hit()]), generator, k=5, clock=FixedClock(step=0.01))
  assert paired["semantic_verifier"] == {"kind": "llm", "model": "fake-llm@rev1"}
  assert set(paired["retrieval_latencies_ms"]) == {c.case_id for c in cases}
  assert set(paired["total_latencies_ms"]) == {c.case_id for c in cases}
  # With a 10 ms clock step: retrieval = first tick, total = both ticks.
  for case_id in paired["retrieval_latencies_ms"]:
    assert 0 < paired["retrieval_latencies_ms"][case_id]
    assert paired["retrieval_latencies_ms"][case_id] <= paired["total_latencies_ms"][case_id]
  assert len(generator.calls) == len(cases)
  assert all(call.context for call in generator.calls)


def test_pair_retrieval_and_answer_rejects_identity_drift():
  from app.rag.llm_verification import pair_retrieval_and_answer

  class Drifting(FakeGenerator):
    def answer(self, request):
      result = super().answer(request)
      self.model_id = "drifted"
      return result

  with pytest.raises(ValueError, match="identity"):
    pair_retrieval_and_answer(make_cases(3), FakeRetriever([_hit()]), Drifting(),
                              k=5, clock=FixedClock())


def test_pair_retrieval_and_answer_propagates_unavailable():
  from app.rag.llm_verification import pair_retrieval_and_answer
  with pytest.raises(GenerationProviderUnavailable):
    pair_retrieval_and_answer(make_cases(2), FakeRetriever([_hit()]),
                              FakeGenerator(fail=True), k=5, clock=FixedClock())


def test_run_calibration_requires_generator_factory_for_verifier():
  """Guard: a verifier identity without a generator factory must not run."""
  import inspect
  from scripts.run_task049_calibration import run_calibration
  params = inspect.signature(run_calibration).parameters
  assert "verifier_model" in params
  assert "verification_generator_factory" in params
  assert params["verifier_model"].default is None
  assert params["verification_generator_factory"].default is None


def test_calibration_refuses_verifier_without_generator_factory(tmp_path):
  """End-to-end guard: the mismatch must fail before any measurement."""
  from scripts.run_task049_calibration import run_calibration
  seed, _, questions, policy = packet(tmp_path)
  seed_path = tmp_path / "seed"
  seed_path.write_text(seed.hex())
  seed_path.chmod(0o600)
  policy_path = tmp_path / "policy.json"
  policy_path.write_text(json.dumps(policy))
  with pytest.raises(ValueError, match="verifier identity"):
    run_calibration(
      repository_root=Path(__file__).resolve().parents[2],
      seed_path=seed_path,
      policy_path=policy_path,
      output_path=tmp_path / "result.json",
      mongo_uri="mongodb://127.0.0.1:1/?directConnection=true",
      qdrant_url="http://127.0.0.1:1",
      model_name="BAAI/bge-m3",
      model_revision="5617a9f61b028005a4858fdac845db406aefb181",
      device="cpu",
      verifier_model="fake-llm@rev1",
      verification_generator_factory=None,
      seed_commitment_field="qualification_seed_sha256",
    )


def test_calibration_pairs_after_selection_and_recomputes_p95(tmp_path):
  """The paired p95 contract: nearest-rank p95 over paired totals.

  Tests the pairing contract directly (p95 recomputed from paired totals,
  shape consumable by retrieval_stage_p95) without stubbing the whole
  ingestion pipeline, which would be a godtest coupled to implementation
  details. The end-to-end wiring is covered by the formal run itself.
  """
  from math import ceil
  from scripts.run_task049_calibration import _paired_p95

  # The paired p95 uses nearest-rank, matching retrieval_stage_p95.
  values = [float(i) for i in range(1, 101)]  # 100 samples
  assert _paired_p95(values) == values[ceil(.95 * 100) - 1]
  # Single-sample edge case.
  assert _paired_p95([42.0]) == 42.0

  # The pairing result shape is exactly what retrieval_stage_p95 consumes.
  from app.rag.llm_verification import pair_retrieval_and_answer
  cases = make_cases(4)
  generator = FakeGenerator()
  paired = pair_retrieval_and_answer(
    cases, FakeRetriever([_hit()]), generator, k=5, clock=FixedClock(step=0.01))
  assert set(paired) == {"semantic_verifier", "retrieval_latencies_ms",
                         "total_latencies_ms"}
  # Every paired total subsumes its retrieval latency (answer adds time).
  for case_id, retrieval_ms in paired["retrieval_latencies_ms"].items():
    assert paired["total_latencies_ms"][case_id] >= retrieval_ms
  # retrieval_stage_p95 accepts the paired shape without error.
  stage = retrieval_stage_p95(
    {"semantic_verifier": paired["semantic_verifier"]},
    [{"cases": [{"case_id": c.case_id,
                 "latency_ms": paired["total_latencies_ms"][c.case_id]}
                for c in cases],
      "retrieval_latencies_ms": paired["retrieval_latencies_ms"]}],
  )
  assert stage is not None and stage > 0


class DegenerateGenerator(FakeGenerator):
  """Fails with a typed generation error for designated task texts."""

  def __init__(self, *, failing_tasks, **kwargs):
    super().__init__(**kwargs)
    self.failing_tasks = set(failing_tasks)
    self.attempts = []

  def answer(self, request):
    from app.rag.errors import InvalidGenerationOutput
    self.attempts.append(request.task)
    if request.task in self.failing_tasks:
      error = InvalidGenerationOutput("invalid inference provider output")
      error.detail = {"stage": "decision", "finish_reason": "length",
                      "reason": "expecting value"}
      raise error
    return super().answer(request)


def test_pair_phase_reports_every_degenerate_case_without_crashing_early():
  """A truncated generation must not abort the phase before the remaining
  cases are measured: the formal run needs the full failure list, not the
  first one, to triage a degenerate verifier."""
  from app.rag.errors import InvalidGenerationOutput
  from app.rag.llm_verification import pair_retrieval_and_answer
  cases = make_cases(4)
  degenerate = {cases[1].task, cases[3].task}
  generator = DegenerateGenerator(failing_tasks=degenerate)
  with pytest.raises(InvalidGenerationOutput) as excinfo:
    pair_retrieval_and_answer(cases, FakeRetriever([_hit()]), generator, k=5,
                              clock=FixedClock(step=0.01))
  error = excinfo.value
  detail = error.detail
  assert set(detail["case_ids"]) == {cases[1].case_id, cases[3].case_id}
  assert detail["reason"] == "degenerate_generation"
  assert detail["attempts"] == 4  # every case was answered exactly once
  assert len(generator.attempts) == 4


def test_pair_phase_keeps_first_error_detail_when_one_case_fails():
  """Single failure keeps the provider's own stage/finish_reason detail for
  triage instead of a generic message."""
  from app.rag.errors import InvalidGenerationOutput
  from app.rag.llm_verification import pair_retrieval_and_answer
  cases = make_cases(2)
  generator = DegenerateGenerator(failing_tasks={cases[0].task})
  with pytest.raises(InvalidGenerationOutput) as excinfo:
    pair_retrieval_and_answer(cases, FakeRetriever([_hit()]), generator, k=5,
                              clock=FixedClock(step=0.01))
  detail = excinfo.value.detail
  assert detail["case_ids"] == [cases[0].case_id]
  assert detail["stage"] == "decision"
  assert detail["finish_reason"] == "length"


def test_build_generator_passes_explicit_timeouts():
  """Long generations need timeouts above the 15 s default at ~25 tok/s."""
  import os
  from scripts.run_task050_llm_qualification import build_generator
  args = type("Args", (), {"base_url": "http://127.0.0.1:8012/v1"})()
  os.environ["INFERENCE_API_KEY"] = "test-key"
  captured = {}

  class RecordingProvider(cli.OpenAICompatibleGenerationProvider):
    def __init__(self, **kwargs):
      captured.update(kwargs)
      super().__init__(**kwargs)

  original = cli.OpenAICompatibleGenerationProvider
  cli.OpenAICompatibleGenerationProvider = RecordingProvider
  try:
    build_generator(args)
  finally:
    cli.OpenAICompatibleGenerationProvider = original
  assert captured.get("read_timeout_seconds", 15.0) >= 60.0


def test_apply_paired_evidence_binds_rows_to_paired_totals():
  """Golden-run row latencies must not contradict the paired re-measurement.

  The paired phase re-measures retrieval under LLM load, so its per-case
  retrieval time can exceed the retrieval-only golden-run latency. Binding
  each row's latency to the paired total makes retrieval_stage_p95's
  0 < retrieval <= row invariant hold on a single evidence source.
  """
  from app.rag.llm_verification import apply_paired_evidence, pair_retrieval_and_answer
  cases = make_cases(4)
  paired = pair_retrieval_and_answer(
    cases, FakeRetriever([_hit()]), FakeGenerator(), k=5,
    clock=FixedClock(step=0.01))
  report = {"cases": [
    {"case_id": c.case_id, "latency_ms": 1.0}  # stale golden-run timings
    for c in cases]}
  report.update(paired)
  apply_paired_evidence(report, paired)
  for row in report["cases"]:
    assert row["latency_ms"] == paired["total_latencies_ms"][row["case_id"]]
  stage = retrieval_stage_p95(
    {"semantic_verifier": paired["semantic_verifier"]}, [report])
  assert stage is not None and stage > 0
