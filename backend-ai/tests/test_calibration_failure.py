"""Only synthetic inputs and offline substitutes for the calibration stores."""
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.rag.errors import InvalidGenerationOutput
from scripts import run_task049_calibration as calibration
from scripts.run_task050_llm_qualification import qualification_checks
from test_task050_llm_qualification import FakeGenerator, FakeRetriever, _hit, make_cases


@pytest.fixture
def offline_calibration(tmp_path, monkeypatch):
  cases = make_cases(4)
  seed = b"s" * 32
  seed_path = tmp_path / "seed"
  seed_path.write_text(seed.hex())
  seed_path.chmod(0o600)
  policy = {"calibration_seed_sha256": calibration.seed_commitment(seed),
            "candidates": {"candidate": {}}}
  policy_path = tmp_path / "policy"
  policy_path.write_text(json.dumps(policy))
  stubs = {}
  for attr in ("assert_no_query_overlap", "SentenceTransformerEmbeddingProvider",
               "MongoClient", "QdrantClient", "QdrantCollectionManager",
               "MongoCanonicalDocumentStore", "LlamaIndexQdrantProjection",
               "LlamaIndexChunkingEngine", "CanonicalIngestionApplication",
               "CanonicalRetriever", "CanonicalBm25Retriever", "RetrievalGoldenRunner"):
    stubs[attr] = MagicMock()
    monkeypatch.setattr(calibration, attr, stubs[attr])
  monkeypatch.setattr(calibration, "subprocess", MagicMock())
  calibration.subprocess.check_output.side_effect = ["a" * 40, ""]
  monkeypatch.setattr(calibration, "httpx", MagicMock())
  stubs["MongoClient"].return_value.admin.command.return_value = {"ok": 1}
  stubs["CanonicalIngestionApplication"].return_value.ingest.return_value = {
    "accepted": 0, "pending": 0}
  monkeypatch.setattr(calibration, "select_candidate", lambda *_: "candidate")
  output = tmp_path / "trial" / "report.json"

  def run(generator):
    calibration.run_calibration(
      repository_root=tmp_path, seed_path=seed_path, policy_path=policy_path,
      output_path=output, mongo_uri="", qdrant_url="", model_name="fake",
      model_revision="dev", device="cpu", verifier_model="test",
      dataset_factory=lambda _: SimpleNamespace(cases=cases, documents=[]),
      candidate_factory=lambda *_: ({"candidate": FakeRetriever([_hit()])}, policy["candidates"]),
      verification_generator_factory=lambda: generator,
    )

  return run, output, cases, policy


def test_rejected_pairing_writes_only_diagnostics_and_still_raises(offline_calibration):
  run, output, cases, policy = offline_calibration

  class BrokenGenerator(FakeGenerator):
    def answer(self, request):
      if request.task in (cases[0].task, cases[2].task):
        raise InvalidGenerationOutput("private text", detail={
          "stage": "decision", "finish_reason": "private text", "raw": request.task})
      return super().answer(request)

  with pytest.raises(InvalidGenerationOutput) as caught:
    run(BrokenGenerator())
  assert caught.value.detail["attempts"] == 4
  calibration.MongoClient.return_value.drop_database.assert_called_once()
  calibration.QdrantClient.return_value.delete_collection.assert_called_once()
  raw = output.read_text()
  assert "private text" not in raw and not any(case.task in raw for case in cases)
  result = json.loads(raw)
  assert result["status"] == "failed"
  assert result["source_git_sha"] == "a" * 40
  assert result["selected_candidate"] is None
  assert result["failure"]["case_ids"] == ["case-0", "case-2"]
  assert set(result["retrieval_latencies_ms"]) == {case.case_id for case in cases}
  assert set(result["total_latencies_ms"]) == {"case-1", "case-3"}
  assert output.stat().st_mode & 0o077 == 0
  with pytest.raises(ValueError, match="failed calibration"):
    qualification_checks(result, policy)


def test_failed_pairing_preserves_concurrent_output(offline_calibration):
  run, output, _, _ = offline_calibration

  class ConcurrentWriter:
    def answer(self, request):
      if not output.exists():
        output.parent.mkdir()
        output.write_text("existing")
      raise InvalidGenerationOutput("invalid")

  with pytest.raises(InvalidGenerationOutput) as caught:
    run(ConcurrentWriter())
  assert output.read_text() == "existing"
  assert isinstance(caught.value.__cause__, FileExistsError)
