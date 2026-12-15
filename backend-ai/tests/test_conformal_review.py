import json
from types import SimpleNamespace

import pytest

from app.evaluation import PANEL_MODELS, freeze_panel
from scripts import conformal_review as review


def test_rank_is_finite_sample_corrected_with_inclusive_ties_and_small_pools():
  # For 10 calibration examples the 90% rank is ceil(11 * .9) = 10.
  assert review.cutoff([.9] * 9 + [.2]) == .2
  assert review.cutoff([.8] * 8) == 0
  with pytest.raises(ValueError):
    review.cutoff([])
  assert review.prediction_set([.3, .3, .3, .1], .3) == {0, 1, 2}
  assert not review.prediction_set([.25] * 4, .26)
  for scores in ([.7, .3], [0, 0, 0, float("nan")], [0, 0, 0, .8]):
    with pytest.raises(ValueError):
      review.prediction_set(scores, .5)


def test_translations_remain_together_even_after_reordering():
  lines = ["A|red|B|blue", "C|green|D|orange"]
  folds = review.paired_folds(lines)
  assert folds == review.paired_folds(lines[::-1])
  assert folds["pl", "A\nContext: red"] == folds["en", "B\nContext: blue"]
  assert folds["pl", "A\nContext: red"] != folds["pl", "C\nContext: green"]
  with pytest.raises(ValueError):
    review.paired_folds(lines + ["A|changed|E|unique"])


def test_held_out_metrics_use_opposite_fold_only_and_do_not_force_empty_sets():
  good = SimpleNamespace(probabilities=[.8, .2, 0, 0], quadrant=0, requires_confirmation=False)
  wrong = SimpleNamespace(probabilities=[.4, .6, 0, 0], quadrant=1, requires_confirmation=True)
  examples = [(0, 0, good)] * 10 + [(1, 0, wrong)] * 10
  result = review.compare(examples)
  assert result["min_probability_by_test_fold"] == [.4, .8]
  assert result["all"]["set_sizes"] == [10, 10, 0, 0, 0]
  assert result["all"]["set_hits"] == result["all"]["top1_hits"] == 10
  assert result["all"]["top2_hits"] == 20
  assert result["confirmation"]["top1_hits"] == 0
  assert result["confirmation"]["top2_hits"] == 10
  assert result["accepted"]["n"] == 10


def test_report_rechecks_panel_and_omits_individual_labels(tmp_path, monkeypatch):
  from app.local_model import LocalMiniLMClassifier
  pairs = tmp_path / "pairs.txt"
  pairs.write_text("".join(f"P{i}|L{i}|E{i}|R{i}\n" for i in range(120)))
  rows = [dict(id=f"{lang}{i}", task=f"{a}{i}", context=f"{b}{i}", language=lang)
          for lang, a, b in [("pl", "P", "L"), ("en", "E", "R")] for i in range(120)]
  panel = freeze_panel(rows, {m: {r["id"]: i % 4 for i, r in enumerate(rows)} for m in PANEL_MODELS}, "writer")
  data = tmp_path / "dataset.json"
  data.write_text(json.dumps(panel))
  (tmp_path / "local_minilm_current.json").write_text('{"generation_id": "test"}')
  monkeypatch.setattr(LocalMiniLMClassifier, "_load_artifacts", lambda self: None)
  monkeypatch.setattr(LocalMiniLMClassifier, "index_path", tmp_path / "index.json")
  (tmp_path / "index.json").write_text('{"items": [{"text": "train"}]}')
  def predict(self, texts, limit):
    confidence = .85 if "\nContext: " in texts[0] else .4
    return [SimpleNamespace(probabilities=[confidence] + [(1-confidence)/3] * 3,
                            quadrant=0, requires_confirmation=confidence < .5) for _ in texts]
  monkeypatch.setattr(LocalMiniLMClassifier, "predict_many", predict)
  result = review.benchmark(data, pairs, tmp_path)
  assert result["production_eligible"] is False
  assert result["title"]["pl"]["confirmation"]["n"] == 120
  assert result["context"]["en"]["accepted"]["n"] == 120
  assert "votes" not in json.dumps(result) and "pl119" not in json.dumps(result)
  panel["examples"][0]["quadrant"] = 2
  data.write_text(json.dumps(panel))
  with pytest.raises(ValueError):
    review.benchmark(data, pairs, tmp_path)
