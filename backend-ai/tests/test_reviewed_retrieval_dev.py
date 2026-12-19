"""Protect the reviewed development baseline separately from the release candidate."""
from types import SimpleNamespace

import pytest

from app.rag import local_evidence
from scripts.reviewed_retrieval_dev import build_reviewed, reviewed_service


@pytest.mark.parametrize("fusion", ["rrf", "dbsf"])
def test_reviewed_path_keeps_full_pool_and_short_evidence(fusion):
  ranker = object()
  lexical = SimpleNamespace(title_weight=10, text_weight=1)
  engine = build_reviewed(object(), lexical, ranker, fusion=fusion)
  core = engine.core
  assert core.fusion_mode == fusion
  assert (core.rrf_k, core.dense_rrf_weight, core.lexical_rrf_weight) == (20, 1, 2)
  assert core.reranker is ranker and core.reranker_candidate_limit == 20
  assert core.reranker_weight == 1 and engine.confidence_policy is not None
  service = reviewed_service(engine, object())
  assert service.knowledge_reviewer is local_evidence
  assert service.prefer_evidence_titles and service.score_threshold == 0


def test_reject_partial_restoration():
  with pytest.raises(ValueError):
    build_reviewed(object(), SimpleNamespace(title_weight=2, text_weight=1), object())
  with pytest.raises(ValueError):
    build_reviewed(object(), SimpleNamespace(title_weight=10, text_weight=1), None)
