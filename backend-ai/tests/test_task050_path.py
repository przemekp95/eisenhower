"""The advertised candidate ID alone cannot distinguish the development variants."""
import json
from pathlib import Path

import pytest

from scripts.check_task050_path import compare
from app.rag.canonical import CanonicalRetriever
from app.rag.hybrid import CanonicalBm25Retriever, PrivateVllmReranker
from app.rag.retrieval_policy import current_policy
from app.rag.llamaindex_engine import LlamaIndexChunkingEngine
from app.rag.task049_evaluation import build_formal_candidates
from app.rag.task050_path import (
  CANDIDATE, FROZEN_MODEL_NAME, FROZEN_MODEL_REVISION, TOP_K, expected_path, runtime_path,
)


def _candidate():
  store = object()
  engine = LlamaIndexChunkingEngine(chunk_size=256, chunk_overlap=32,
                                    pipeline_version="llama-sentence-256-32-v1")
  args = {"embedding_version": "bge-m3-v1", "chunking_engine": engine}
  dense = CanonicalRetriever(None, store, **args)
  lexical = CanonicalBm25Retriever(store, title_weight=2, **args)
  candidates, configs = build_formal_candidates(dense, lexical, object.__new__(PrivateVllmReranker))
  policy = Path(__file__).parents[1] / "evaluation/retrieval-task050-v1/policy-v2.json"
  assert configs == current_policy(json.loads(policy.read_bytes()))["candidates"]
  return candidates[CANDIDATE]


def _snapshot(candidate):
  return runtime_path(CANDIDATE, candidate, FROZEN_MODEL_NAME, FROZEN_MODEL_REVISION, TOP_K)


@pytest.mark.parametrize("change", ["rrf", "bge", "title", "threshold", "chunk", "multiplier", "parallel",
                                    "rrf_k", "limit", "weight"])
def test_real_retriever_drift_is_blocked_even_if_name_and_policy_are_unchanged(change):
  candidate = _candidate()
  assert _snapshot(candidate) == expected_path()
  hybrid = candidate.delegate
  target, field, value = {
    "rrf": (hybrid.core, "fusion_mode", "dbsf"),
    "bge": (hybrid.core, "reranker", object()),
    "title": (hybrid.lexical_retriever, "title_weight", 2),
    "threshold": (candidate, "score_threshold", 0.0),
    "chunk": (hybrid.lexical_retriever.chunking_engine, "pipeline_version", "catalog-dev"),
    "multiplier": (hybrid, "candidate_multiplier", 1),
    "parallel": (hybrid, "parallel_search", False),
    "rrf_k": (hybrid.core, "rrf_k", 60),
    "limit": (hybrid.core, "reranker_candidate_limit", 19),
    "weight": (hybrid.core, "reranker_weight", 0.5),
  }[change]
  setattr(target, field, value)
  with pytest.raises(ValueError, match="execution path"):
    _snapshot(candidate)


def test_compare_requires_matching_execution_and_dataset():
  report = {"execution_path": expected_path(), "mode": "retrieval_only"}
  run = {"reports": {CANDIDATE: report}, "model": {"device": "cpu"},
         "dataset_cases_sha256": "a", "dataset_documents_sha256": "b",
         "source_git_sha": "c", "policy_sha256": "d", "evidence_scope": "dev",
         "configurations": {CANDIDATE: {"k": 5}}}
  assert compare([run, run])["mode"] == "retrieval_only"
  for key in ("dataset_cases_sha256", "dataset_documents_sha256", "evidence_scope", "model"):
    with pytest.raises(ValueError):
      compare([run, {**run, key: "different"}])
  for path in (None, {**expected_path(), "fusion": "dbsf"}, expected_path(answer="reviewed")):
    with pytest.raises(ValueError):
      compare([{**run, "reports": {CANDIDATE: {**report, "execution_path": path}}}])
