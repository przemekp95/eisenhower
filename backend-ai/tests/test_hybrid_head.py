"""Portable parameters for the four-class lexical and semantic classifier."""
import json

import numpy as np
import pytest

from scripts.compare_classifiers import _scores


TEXTS = ["odbierz telefon", "plan next month", "usuń reklamę", "pilny termin"] * 2
LABELS = [1, 2, 3, 0] * 2
VECTORS = [[0.1, 0.9], [0.2, 0.8], [0.3, 0.7], [0.4, 0.6]] * 2


def test_json_round_trip_matches_benchmark_for_seen_unseen_and_partial_words():
  from app.hybrid_head import HybridHead

  queries = ["odbierz telefon", "pilnego terminu", "next year", "zzzzzz"]
  vectors = VECTORS[:4]
  reference = _scores(TEXTS, VECTORS, LABELS, list(range(8)), [0, 1, 2, 3], queries, vectors, 7)
  head = HybridHead.fit(TEXTS, VECTORS, LABELS)
  serialized = json.dumps(head.to_dict(), allow_nan=False, sort_keys=True)
  loaded = HybridHead.from_dict(json.loads(serialized))
  for candidate in (head, loaded):
    np.testing.assert_allclose(candidate.logits(queries, vectors), reference["minilm_word_char_logistic"], atol=1e-12)
    assert candidate.logits([], []) == []
    with pytest.raises(ValueError):
      candidate.logits(["wrong dimension"], [[1.0]])
    with pytest.raises(ValueError):
      candidate.logits(["invalid"], [[0, np.inf]])


def test_hybrid_rejects_misaligned_training_inputs_and_missing_classes():
  from app.hybrid_head import HybridHead

  for labels in ([0] * 8, LABELS[:-1], [True, 2, 3, 0] * 2, [1, 2, 3, 4] * 2, [0.0, 1, 2, 3] * 2):
    with pytest.raises(ValueError):
      HybridHead.fit(TEXTS, VECTORS, labels)
  with pytest.raises(ValueError):
    HybridHead.fit(TEXTS, VECTORS[:-1], LABELS)


def test_hybrid_rejects_corrupted_or_incompatible_artifacts():
  from app.hybrid_head import HybridHead

  head = HybridHead.fit(TEXTS, VECTORS, LABELS)
  for patch in (
    {"classes": [1, 0, 2, 3]}, {"embedding_dim": 3}, {"intercept": [0.0] * 3},
    {"intercept": [0, 0, np.nan, 0]}, {"coefficients": [[0.0]] * 4}, {"version": 2}, {"version": True}, {"classes": [False, 1, 2, 3]},
    {"word": {"terms": ["duplicate", "duplicate"], "idf": [1, 1]}},
    {"char": {"terms": ["xyz"], "idf": [-1]}},
  ):
    with pytest.raises(ValueError):
      HybridHead.from_dict({**head.to_dict(), **patch})
  with pytest.raises(ValueError):
    HybridHead.from_dict({})


def test_cross_calibration_predicts_every_training_group_once_without_fitting_its_words(monkeypatch):
  from app.hybrid_head import HybridHead

  texts = [f"word{i}" for i in range(8)]
  folds = [(list(range(4)), list(range(4, 8))), (list(range(4, 8)), list(range(4)))]
  observed = []
  original = HybridHead.logits

  def checked(head, queries, vectors):
    assert set(queries).isdisjoint(head.word.vocabulary_)
    observed.extend(queries)
    return original(head, queries, vectors)

  monkeypatch.setattr(HybridHead, "logits", checked)
  head, temperature = HybridHead.fit_calibrated(texts, VECTORS, LABELS, folds)
  assert sorted(observed) == texts
  assert set(texts) == set(head.word.vocabulary_)
  assert 0.5 <= temperature <= 5.01
