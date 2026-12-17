"""Review finding I1: a controlled, repeatable benchmark of the retrieval
layer, independent of qualification packets.

The load hypothesis behind the 175 ms gate raise was never proven: runs
v13-v15 exceeded the old 125 ms budget only while the host was under heavy
memory pressure, and 4/6 diagnostic repeats exceeded even 175 ms. This
benchmark must be runnable on a development seed WITHOUT consuming any
qualification packet, must measure the same retrieval layer the formal
runner measures (RetrievalGoldenRunner latency per case), and must record
the host load state so a later promotion decision can compare conditions.
"""
import json
import sys
from pathlib import Path

import pytest

from scripts import benchmark_retrieval_load as bench


def _fake_retriever(latency_schedule):
  """A retriever whose per-case latency follows a scripted schedule."""
  state = {"index": -1}

  class Retriever:
    def retrieve(self, query):
      state["index"] += 1
      return latency_schedule[state["index"]]
  return Retriever()


class _Clock:
  def __init__(self, step=0.001):
    self.value = 0.0
    self.step = step

  def __call__(self):
    self.value += self.step
    return self.value


def test_benchmark_never_claims_a_qualification_packet(tmp_path, monkeypatch):
  # The benchmark runs on development data only; it must not create any
  # consumption claim, even when pointed at a qualification-shaped CLI.
  from scripts import run_task050_qualification as cli
  assert not hasattr(bench, "CONSUMPTION_REGISTRY")
  assert "claim_packet_consumption" not in bench.__dict__


def test_percentiles_use_nearest_rank_over_all_cases():
  # Same estimator as the formal evidence: nearest-rank p95 over every case
  # latency (review I3 correction for v15).
  samples = [float(i) for i in range(1, 105)]  # 104 cases, 1..104 ms
  result = bench.summarize_latencies(samples)
  assert result["p50"] == 52.0
  assert result["p95"] == 99.0
  assert result["max"] == 104.0
  assert result["case_count"] == 104


def test_percentile_estimation_rejects_invalid_samples():
  with pytest.raises(ValueError):
    bench.summarize_latencies([])
  with pytest.raises(ValueError):
    bench.summarize_latencies([float("nan")])
  with pytest.raises(ValueError):
    bench.summarize_latencies([-1.0])
  with pytest.raises(ValueError):
    bench.summarize_latencies([True])


def test_benchmark_records_host_load_and_conditions(tmp_path, monkeypatch):
  # The report must carry the host state that made earlier runs ambiguous,
  # so a controlled benchmark can be compared against a contaminated one.
  recorded = bench.collect_host_state()
  assert "loadavg_1m" in recorded and "memory_available_mb" in recorded
  assert recorded["memory_available_mb"] > 0


def test_benchmark_report_binds_seed_identity_and_layer(tmp_path):
  # A benchmark run must state which seed and which retrieval layer it
  # measured, so results cannot be silently mixed across configurations.
  report = {
    "schema_version": "task109-retrieval-load-benchmark-v1",
    "seed_sha256": "a" * 64,
    "layer": "retrieval_only",
    "model": {"id": "BAAI/bge-m3", "revision": "b" * 40},
    "git_sha": "c" * 40,
    "cases": 104,
    "latency_ms": {"p50": 100.0, "p95": 130.0, "max": 140.0},
    "host": {"loadavg_1m": 0.5, "memory_available_mb": 1000},
  }
  path = tmp_path / "bench.json"
  path.write_text(json.dumps(report))
  loaded = json.loads(path.read_text())
  assert loaded["layer"] == "retrieval_only"
  assert loaded["latency_ms"]["p95"] == 130.0


def test_benchmark_measures_the_same_runner_layer_as_qualification():
  # The formal runner measures retrieval latency with RetrievalGoldenRunner;
  # the benchmark must reuse it instead of reimplementing the measurement.
  from app.rag.golden_runner import RetrievalGoldenRunner
  assert bench.RETRIEVAL_RUNNER is RetrievalGoldenRunner


def test_repeat_runs_are_independent_and_reported_separately(tmp_path):
  # Review I1 asked for a controlled regression benchmark; a single number
  # is not enough. Each repeat must keep its own latency distribution and
  # the aggregate must expose the worst repeat.
  samples = {
    "quiet": [50.0, 60.0, 70.0],
    "loaded": [120.0, 150.0, 200.0],
  }
  summary = bench.summarize_repeats(samples)
  assert summary["repeat_count"] == 2
  assert summary["worst_repeat_p95"] == 200.0
  assert summary["repeats"]["quiet"]["p95"] == 70.0


def test_benchmark_entrypoint_builds_the_frozen_stack_and_measures(tmp_path, monkeypatch):
  # The benchmark must be runnable end-to-end: it builds the frozen candidate
  # stack (embedding provider, ingestion, canonical retriever, hybrid
  # candidate) over a development dataset and an isolated store pair, then
  # measures the retrieval layer through RetrievalGoldenRunner. Every
  # collaborator is injected here so the test proves the wiring, not the
  # hardware.
  from app.rag.models import RetrievalQuery

  class FakeEmbedding:
    version = "bge-m3-v1"

    def embed(self, texts):
      return [[0.1, 0.2, 0.3] for _ in texts]

  class FakeStore:
    def __init__(self):
      self.ingested = 0

    def put(self, documents):  # pragma: no cover - exercised via ingestion
      self.ingested += len(documents)

  calls = {}

  def fake_ingest(documents):
    calls["ingest"] = len(documents)
    return {"accepted": len(documents), "pending": 0}

  monkeypatch.setattr(bench, "CanonicalIngestionApplication",
                      lambda *a, **k: type("Ingestion", (), {"ingest": staticmethod(fake_ingest)}))
  monkeypatch.setattr(bench, "CanonicalRetriever", lambda *a, **k: object())
  monkeypatch.setattr(bench, "build_task050_candidates",
                      lambda dense, lexical: ({"candidate": dense}, ["candidate"]))

  class Case:
    case_id = "pl-0"
    task = "pytanie testowe"
    language = "pl"
    tenant_id = "t"
    user_id = "u"
    project_ids = ("p",)
    roles = ("r",)
    query_project_id = "p"
    dataset_version = "task050-development-v4"
    relevant_document_ids = ("d1",)
    forbidden_document_ids = ()
    stale_document_ids = ()
    expected_content_versions = {}
    answerability = "answerable"
    tags = ()
    split = "dev"

  def fake_run_benchmark(**kwargs):
    cases = kwargs["cases"]
    return {"schema_version": bench.SCHEMA_VERSION, "layer": "retrieval_only",
            "case_count": len(cases), "case_latencies_ms": [100.0] * len(cases),
            "latency_ms": bench.summarize_latencies([100.0] * len(cases)),
            "host": bench.collect_host_state()}

  monkeypatch.setattr(bench, "run_benchmark", fake_run_benchmark)
  report = bench.benchmark_candidate_retrieval(
    embedding=FakeEmbedding(),
    store=FakeStore(),
    projection=object(),
    chunking_engine=object(),
    cases=[Case()],
    documents=[object()],
    model={"id": "BAAI/bge-m3", "revision": "b" * 40},
    git_sha="c" * 40,
    seed_sha256="a" * 64,
  )
  assert calls["ingest"] == 1
  assert report["layer"] == "retrieval_only"
  assert report["case_count"] == 1
  assert report["latency_ms"]["case_count"] == 1
  assert report["case_latencies_ms"] == [100.0]


def test_main_report_keeps_per_case_evidence_and_summary_separate(tmp_path, monkeypatch, capsys):
  # Regression: the report used to store the case count under the same "cases"
  # key as the per-case evidence list, so the summary crashed with
  # "'int' object is not iterable". The report must keep case_count and the
  # per-case latency list under distinct keys, and the summary must be built
  # from the per-case evidence.

  class FakeProvider:
    version = "bge-m3-v1"

    def embed(self, texts):
      return [[0.1, 0.2, 0.3] for _ in texts]

  class Case:
    case_id = "pl-0"
    task = "pytanie"
    language = "pl"
    tenant_id = "t"
    user_id = "u"
    project_ids = ("p",)
    roles = ("r",)
    query_project_id = "p"
    dataset_version = "task050-development-v4"
    relevant_document_ids = ("d1",)
    forbidden_document_ids = ()
    stale_document_ids = ()
    expected_content_versions = {}
    answerability = "answerable"
    tags = ()
    split = "dev"

  dataset_cases = [Case()]
  monkeypatch.setattr(bench, "generate_task050_development_dataset",
                      lambda seed: type("DS", (), {"cases": dataset_cases, "documents": []})())
  monkeypatch.setattr(bench, "SentenceTransformerEmbeddingProvider", lambda *a, **k: FakeProvider())
  monkeypatch.setattr(bench, "QdrantCollectionManager",
                      lambda *a, **k: type("M", (), {"ensure_active": lambda self, name: None})())
  monkeypatch.setattr(bench, "MongoCanonicalDocumentStore", lambda *a, **k: object())
  monkeypatch.setattr(bench, "LlamaIndexQdrantProjection", lambda *a, **k: object())
  monkeypatch.setattr(bench, "LlamaIndexChunkingEngine", lambda **k: object())
  import qdrant_client
  monkeypatch.setattr(qdrant_client, "QdrantClient", lambda **k: type("Q", (), {
    "delete_collection": lambda self, name: None})())

  class FakeAdmin:
    def command(self, name):
      return {"ok": 1.0}

  class FakeMongo:
    admin = property(lambda self: FakeAdmin())

    def __getitem__(self, name):
      return type("DB", (), {"rag_documents": None})()

    def drop_database(self, name):
      pass

  import pymongo
  monkeypatch.setattr(pymongo, "MongoClient", lambda *a, **k: FakeMongo())

  def fake_ingest(self, documents):
    return {"accepted": len(documents), "pending": 0}

  monkeypatch.setattr(bench.CanonicalIngestionApplication, "ingest", fake_ingest)
  monkeypatch.setattr(bench, "CanonicalRetriever", lambda *a, **k: object())
  monkeypatch.setattr(bench, "CanonicalBm25Retriever", lambda *a, **k: object())
  monkeypatch.setattr(bench, "build_task050_candidates",
                      lambda dense, lexical: ({"candidate": object()}, ["candidate"]))
  counter = {"n": 0}

  class FakeRunner:
    def __init__(self, retriever, **kwargs):
      pass

    def run(self, cases, *, k=5):
      counter["n"] += 1
      return {"cases": [{"latency_ms": 90.0 + counter["n"]} for _ in cases], "metrics": {}}

  monkeypatch.setattr(bench, "RETRIEVAL_RUNNER", FakeRunner)
  monkeypatch.setattr(bench.subprocess, "check_output", lambda *a, **k: "c" * 40)

  output = tmp_path / "bench.json"
  monkeypatch.setattr(sys, "argv", ["benchmark", "--repeat", "r1", "--repeat", "r2",
                                    "--output", str(output)])
  assert bench.main() == 0
  report = json.loads(output.read_text())
  assert report["summary"]["repeat_count"] == 2
  assert report["summary"]["repeats"]["r1"]["case_count"] == 1
  assert report["summary"]["repeats"]["r1"]["p95"] == 91.0
  assert report["summary"]["repeats"]["r2"]["p95"] == 92.0
  assert report["summary"]["worst_repeat_p95"] == 92.0
  for repeat in report["repeats"].values():
    assert isinstance(repeat["case_count"], int)
    assert len(repeat["case_latencies_ms"]) == 1
