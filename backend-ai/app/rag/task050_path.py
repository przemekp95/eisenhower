"""Identify the actual retrieval and answer path independently of display names."""
from dataclasses import asdict
import json

from .hybrid import PrivateVllmReranker

LEGACY = "bge-m3-dbsf-d2-l1-confidence-id-v2"
CANDIDATE = "bge-m3-rrf-d1-l2-bge20-v9"
FROZEN_MODEL_NAME = "BAAI/bge-m3"
FROZEN_MODEL_REVISION = "5617a9f61b028005a4858fdac845db406aefb181"
DIRECT = "knowledge-answer/full-retrieved-chunks"
TOP_K = 5


def formal_configuration():
  return {
    "strategy": "hybrid-score-confidence-v2", "score_threshold": 0.4,
    "fusion_mode": "rrf", "dense_weight": 1.0, "lexical_weight": 2.0,
    "rrf_k": 20, "title_weight": 10.0, "identifier_evidence_required": True,
    "reranker": PrivateVllmReranker.model_id, "reranker_limit": 20,
    "reranker_weight": 1.0, "parallel": True,
    "confidence": {"dense_top_min": 0.4, "strong_dense_top_min": 0.61,
                   "dense_margin_min": 0.05, "lexical_top_min": 2.0,
                   "dense_confirmation_k": 2, "moderate_dense": 0.45, "winner_ratio": 2.0, "pool_ratio": 1.2,
                   "min_raw_score": 0.0001, "relative_tie": 0.02, "require_subject": True},
  }


def expected_path(*, answer=None):
  return {
    "candidate": CANDIDATE, "fusion": "rrf", "dense_weight": 1.0, "lexical_weight": 2.0,
    "title_weight": 10.0, "text_weight": 1.0, "reranker": PrivateVllmReranker.model_id,
    "rrf_k": 20, "reranker_limit": 20, "reranker_weight": 1.0, "parallel": True, "k": 5,
    "candidate_multiplier": 4, "threshold": 0.4,
    "confidence": {"dense_top_min": 0.4, "strong_dense_top_min": 0.61, "dense_margin_min": 0.05,
                   "lexical_top_min": 2.0, "weak_lexical_agreement_k": 5,
                   "dense_confirmation_k": 2, "moderate_dense": 0.45, "winner_ratio": 2.0, "pool_ratio": 1.2,
                   "min_raw_score": 0.0001, "relative_tie": 0.02, "require_subject": True},
    "pipeline": "llama-sentence-256-32-v1", "chunk_size": 256, "chunk_overlap": 32,
    "embedding": FROZEN_MODEL_NAME, "revision": FROZEN_MODEL_REVISION,
    "embedding_version": "bge-m3-v1", "answer": answer,
  }


def same_path(actual, expected):
  # Distinguish JSON booleans from numeric weights.
  return json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True)


def runtime_path(name, candidate, model, revision, k):
  """Inspect live objects before recording evidence, without invoking inference."""
  hybrid = candidate.delegate
  core = hybrid.core
  lexical = hybrid.lexical_retriever
  dense = hybrid.dense_retriever
  engine = lexical.chunking_engine
  splitter, = engine.pipeline.transformations
  if (not isinstance(core.reranker, PrivateVllmReranker)
      or dense.chunking_engine is not engine or dense.embedding_version != lexical.embedding_version
      or dense.document_store is not lexical.document_store or hybrid.confidence_policy is None):
    raise ValueError("Inconsistent TASK-050 execution path")
  actual = {
    "candidate": name, "fusion": core.fusion_mode, "dense_weight": core.dense_rrf_weight,
    "lexical_weight": core.lexical_rrf_weight, "title_weight": lexical.title_weight,
    "text_weight": lexical.text_weight, "reranker": core.reranker.model_id,
    "rrf_k": core.rrf_k, "reranker_limit": core.reranker_candidate_limit,
    "reranker_weight": core.reranker_weight, "parallel": hybrid.parallel_search,
    "k": k, "candidate_multiplier": hybrid.candidate_multiplier, "threshold": candidate.score_threshold,
    "confidence": asdict(hybrid.confidence_policy), "pipeline": engine.pipeline_version,
    "chunk_size": splitter.chunk_size, "chunk_overlap": splitter.chunk_overlap,
    "embedding": model, "revision": revision, "embedding_version": dense.embedding_version,
    "answer": None,
  }
  if not same_path(actual, expected_path()):
    raise ValueError("Unexpected TASK-050 execution path")
  return actual


def require_paired_path(result, policy):
  reports = result.get("reports")
  model = result.get("model")
  valid_reports = (isinstance(reports, dict) and set(reports) == {CANDIDATE}
                   and isinstance(reports[CANDIDATE], dict))
  valid_model = (isinstance(model, dict) and model.get("id") == FROZEN_MODEL_NAME
                 and model.get("revision") == FROZEN_MODEL_REVISION
                 and model.get("embedding_version") == "bge-m3-v1")
  if (not valid_reports or not valid_model
      or not same_path(result.get("configurations"), policy["candidates"])
      or reports[CANDIDATE].get("mode") != "retrieval_plus_llm"
      or not same_path(reports[CANDIDATE].get("execution_path"), expected_path(answer=DIRECT))):
    raise ValueError("Missing or mismatched TASK-050 execution path")
