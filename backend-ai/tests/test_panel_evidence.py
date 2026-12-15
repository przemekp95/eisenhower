import copy
import json

import pytest

from app import evaluation
from app.config import load_settings
from scripts import machine_review as review


def sample():
  rows = [dict(id=str(i), language="pl" if i < 128 else "en", task=f"Task {i}", context=f"details {i}")
          for i in range(256)]
  votes = {model: {row["id"]: i % 4 for i, row in enumerate(rows)} for model in review.MODELS}
  return rows, votes


def test_machine_evidence_is_distinct_replayable_and_fails_closed(tmp_path):
  rows, votes = sample()
  for i, model in enumerate(review.MODELS):
    votes[model]["0"] = i
  dataset = evaluation.freeze_panel(rows, votes, "other-generator")
  path = tmp_path / "panel.json"
  path.write_text(json.dumps(dataset))
  data = evaluation.load_evaluation_dataset(path, training_texts=[])
  assert data["governance"]["approval_kind"] == "machine-panel-v1"
  assert "approved_by" not in data["governance"]
  assert len(data["examples"]) == 255
  assert evaluation.evaluation_governance_issues(data, profile="production") == []
  for key in ("quadrant", "language", "text"):
    changed = copy.deepcopy(data)
    changed["examples"][0][key] = 3 if key == "quadrant" else "en"
    assert evaluation.evaluation_governance_issues(changed, profile="production")
  data["governance"]["panel"]["votes"][review.MODELS[0]]["0"] = 2
  assert evaluation.evaluation_governance_issues(data, profile="production")


def test_panel_rejects_bad_evidence():
  rows, votes = sample()
  with pytest.raises(ValueError):
    evaluation.freeze_panel(rows, votes, review.MODELS[1])
  with pytest.raises(ValueError):
    evaluation.freeze_panel(rows[:-20], votes, "writer")
  with pytest.raises(ValueError):
    evaluation.freeze_panel(rows, dict(list(votes.items())[:2]), "writer")
  for i in range(70):
    votes[review.MODELS[0]][str(i)] = (i + 1) % 4
  with pytest.raises(ValueError):
    evaluation.freeze_panel(rows, votes, "writer")


def test_context_coverage_and_conservative_discard():
  settings = load_settings({"APP_ENV": "test", "LOCAL_MODEL_EVALUATION_PROFILE": "production"})
  assert settings.local_model_minimum_automatic_coverage == .60
  assert evaluation.decision_threshold(3, .55) == .98
  assert evaluation.decision_threshold(3, .99) == .99
  assert evaluation.decision_threshold(2, .55) == .55


def test_freeze_from_local_checkpoints_rejects_reuse_and_stale_input(tmp_path):
  from hashlib import sha256
  rows, votes = sample()
  pool = tmp_path / "pool.jsonl"
  pool.write_text("".join(json.dumps(row) + "\n" for row in rows))
  digest = sha256(pool.read_bytes()).hexdigest()
  review.collect_panel(rows, tmp_path, lambda model, batch: [votes[model][r["id"]] for r in batch])
  with pytest.raises(ValueError):
    review.freeze_local_pool(review.POOL, tmp_path, "writer", review.sha256(review.POOL))
  with pytest.raises(ValueError):
    review.freeze_local_pool(pool, tmp_path, "writer", "0" * 64)
  path = review.freeze_local_pool(pool, tmp_path, "writer", digest)
  assert path.stat().st_mode & 0o077 == 0
  with pytest.raises(FileExistsError):
    review.freeze_local_pool(pool, tmp_path, "writer", digest)
  data = evaluation.load_evaluation_dataset(path, training_texts=[])
  assert not evaluation.evaluation_governance_issues(data, profile="production")


def test_screen_checks_calibration_language_and_titles():
  result = dict(coverage=.60, accepted_accuracy=.91, accepted_urgent_discards=0)
  assert review.screen(result, title=False)["passed"]
  assert not review.screen(dict(result, coverage=.59), title=False)["passed"]
  assert review.screen(dict(result, coverage=.30), title=True)["passed"]
  assert not review.screen(dict(result, accepted_accuracy=.89), title=True)["passed"]
  assert not review.screen(result, title=False, ece=.11, f1=.79)["passed"]
  assert not review.screen(result, title=False, ece=.09, f1=.76, language="pl")["passed"]


def test_panel_requires_both_input_formats_and_languages():
  from app import classifier_gate
  settings = load_settings({"APP_ENV": "test", "LOCAL_MODEL_EVALUATION_PROFILE": "production"})
  metrics = dict(accepted_accuracy=.91, accepted_urgent_discards=0, coverage=.60, threshold=.55, discard_threshold=.98)
  slices = {key: dict(metrics) for key in ("context.pl", "context.en", "title.pl", "title.en")}
  assert not classifier_gate.panel_slices_pass(settings, slices)
  for lang in ("pl", "en"):
    slices[f"title.{lang}"]["threshold"] = .95
  assert not classifier_gate.panel_slices_pass(settings, slices)
  for lang in ("pl", "en"):
    slices[f"title.{lang}"]["threshold"] = .98
  assert classifier_gate.panel_slices_pass(settings, slices)
  slices["title.pl"]["coverage"] = .3
  assert classifier_gate.panel_slices_pass(settings, slices)
  for change in (dict(accepted_accuracy=.89), dict(accepted_urgent_discards=1), dict(accepted_accuracy=None)):
    assert not classifier_gate.panel_slices_pass(settings, {**slices, "title.pl": {**slices["title.pl"], **change}})
  assert not classifier_gate.panel_slices_pass(settings, {})


def test_repeated_templates_cannot_be_frozen_as_independent_evidence():
  rows, votes = sample()
  for row in rows:
    row["context"] = "One shared sentence"
  with pytest.raises(ValueError, match="distinct"):
    evaluation.freeze_panel(rows, votes, "writer")


def test_panel_metrics_separate_title_from_context_and_handle_unsafe_deletion():
  from app.local_model import panel_metrics
  examples = [{"language": lang, "quadrant": 0} for lang in ("pl", "en")]
  correct = [.99, .01, 0, 0]
  unsafe = [0, 0, 0, 1.]
  report = panel_metrics(examples, [correct, correct], [unsafe, correct], .55)
  assert report["title.pl"]["accepted_urgent_discards"] == 1
  assert report["context.pl"]["accepted_accuracy"] == 1
  assert report["title.en"]["accepted_urgent_discards"] == 0


def test_blind_titles_must_also_be_held_out(tmp_path):
  rows, votes = sample()
  data = evaluation.freeze_panel(rows, votes, "writer")
  path = tmp_path / "bound.json"
  path.write_text(json.dumps(data))
  with pytest.raises(ValueError, match="overlap"):
    evaluation.load_evaluation_dataset(path, training_texts=[" TASK  0\nContext: different details"])


def test_panel_screen_never_accepts_nan():
  bad = dict(coverage=.80, accepted_accuracy=float("nan"), accepted_urgent_discards=0)
  assert not review.screen(bad, title=True)["passed"]


def test_freeze_checks_title_reuse_before_requesting_votes(tmp_path, monkeypatch):
  rows, _ = sample()
  previous = tmp_path / "development.jsonl"
  previous.write_text(json.dumps({"task": "  TASK   13  "}) + "\n")
  pool = tmp_path / "held-out.jsonl"
  monkeypatch.setattr(review, "collect_panel", lambda *_: pytest.fail("No votes on contaminated tasks"))
  for exclusions in ([previous], []):
    if not exclusions:
      rows[6]["task"] = "  TASK  13 "
    pool.write_text("".join(json.dumps(row) + "\n" for row in rows))
    with pytest.raises(ValueError, match="fresh"):
      review.freeze_local_pool(pool, tmp_path, "writer", review.sha256(pool), exclude_pools=exclusions)


def test_failed_panel_identifies_weak_pairs_without_exposing_tasks(tmp_path):
  rows, votes = sample()
  pool = tmp_path / "pool.jsonl"
  pool.write_text("".join(json.dumps(row) + "\n" for row in rows))
  for i in range(70):
    votes[review.MODELS[0]][str(i)] = (i + 1) % 4
  review.collect_panel(rows, tmp_path, lambda model, batch: [votes[model][r["id"]] for r in batch])
  with pytest.raises(ValueError, match="Weak pairwise reviewer agreement") as issue:
    review.freeze_local_pool(pool, tmp_path, "writer", review.sha256(pool))
  error = str(issue.value)
  assert error.count("kappa=") == 2 and error.count("raw=") == 2
  assert all(name in error for name in review.MODELS)
  assert "Task 0" not in error and "details" not in error
  assert not (tmp_path / "machine-evaluation.json").exists()


def test_panel_floors_apply_to_titles_before_rounding_and_never_lower_configuration():
  from app.local_model import panel_metrics
  examples = [{"language": lang, "quadrant": 0} for lang in ("pl", "en")]
  rows = [[.97999, .02001, 0, 0], [.98, .02, 0, 0]]
  report = panel_metrics(examples, rows, rows, .55)
  assert report["title.pl"]["accepted_count"] == 0
  assert report["title.en"]["accepted_count"] == 1
  assert report["context.pl"]["accepted_count"] == 1
  assert panel_metrics(examples, rows, rows, .99)["title.en"]["threshold"] == .99


def test_repeated_reviewer_is_one_vote_and_replays_every_pass(tmp_path):
  rows, votes = sample()
  original = votes[review.MODELS[2]]
  second, third = original.copy(), original.copy()
  second["0"] = third["0"] = 1
  second["1"], third["1"] = 0, 3
  second["2"] = 0
  effective = evaluation.stable_ballots(votes, [second, third])
  assert len(effective) == 3 and original["0"] == 0
  assert [effective[review.MODELS[2]][key] for key in ("0", "1", "2")] == [1, 1, 2]
  data = evaluation.freeze_panel(rows, votes, "writer", repeats=[second, third])
  assert data["examples"][0]["quadrant"] == 0
  assert data["governance"]["pairwise_agreement"][1]["agreement_count"] == 255
  path = tmp_path / "panel.json"
  path.write_text(json.dumps(data))
  loaded = evaluation.load_evaluation_dataset(path, training_texts=[])
  assert not evaluation.evaluation_governance_issues(loaded, profile="production")
  loaded["governance"]["panel"]["repeats"][0]["0"] = 0
  assert evaluation.evaluation_governance_issues(loaded, profile="production")


def test_repeats_reject_incomplete_or_unstable_ballots():
  rows, votes = sample()
  last = votes[review.MODELS[2]]
  for repeats in ([], [last], [last, {}], [last, dict(last, invalid=2)],
                  [last, {**last, "4": True}], [last, {**last, "5": 77}]):
    with pytest.raises(ValueError):
      evaluation.freeze_panel(rows, votes, "writer", repeats=repeats)
  with pytest.raises(ValueError, match="unstable"):
    evaluation.freeze_panel(rows, votes, "writer", repeats=[
      {k: (v+offset) % 4 for k, v in last.items()} for offset in (1, 2)
    ])


def test_all_reviewer_passes_are_shuffled_complete_and_resumable(tmp_path):
  rows, votes = sample()
  calls = {name: [] for name in review.MODELS}

  def ask(name, batch):
    calls[name].extend(r["id"] for r in batch)
    return [votes[name][r["id"]] for r in batch]

  ballots, repeats = review.collect_panel(rows, tmp_path, ask)
  assert ballots == votes and repeats == [votes[review.MODELS[2]]] * 2
  assert [len(calls[k]) for k in review.MODELS] == [256, 256, 768]
  ids = calls[review.MODELS[2]]
  assert len({tuple(ids[i:i+256]) for i in range(0, 768, 256)}) == 3
  assert review.collect_panel(rows, tmp_path, None) == (ballots, repeats)
  (tmp_path / "machine-4-0.json").write_bytes((tmp_path / "machine-3-0.json").read_bytes())
  with pytest.raises(ValueError, match="Stale"):
    review.collect_panel(rows, tmp_path, None)


def test_panel_stores_replayable_repeat_counts_and_single_pass_baseline():
  rows, votes = sample()
  original = votes[review.MODELS[2]]
  first, second = original.copy(), original.copy()
  original["0"] = 2
  first["1"], second["1"] = 2, 0
  data = evaluation.freeze_panel(rows, votes, "writer", repeats=[first, second])
  audit = data["governance"]["repeat_audit"]
  assert audit["changed"] == 1 and audit["three_way_splits"] == 1
  assert audit["unanimous"] == 254
  assert audit["reviewer"] == review.MODELS[2]
  assert audit["first_pass_agreement"][0]["agreement_count"] == 255
  assert "disagreement_ids" not in audit["first_pass_agreement"][0]
  audit["changed"] = 99
  assert evaluation.evaluation_governance_issues(data, profile="production")


def panel_report():
  settings = load_settings({"APP_ENV": "test", "LOCAL_MODEL_EVALUATION_PROFILE": "production",
                            "LOCAL_MODEL_APPROVED_EVALUATION_SHA256": "a" * 64})
  threshold = settings.local_model_confidence_threshold

  def decisions(size, accepted, correct, cutoff):
    return dict(accepted_count=accepted, rejected_count=size - accepted, accepted_urgent_discards=0,
                accepted_accuracy=round(correct / accepted, 6), threshold=cutoff, discard_threshold=.98,
                coverage=round(accepted / size, 6), confirmation_rate=round((size - accepted) / size, 6))

  report = dict(candidate=dict(sample_count=296, macro_f1=.95, calibration=dict(ece=.03, nll=.2, brier=.1),
                               per_class={str(i): dict(f1=.95) for i in range(4)},
                               by_language={lang: dict(sample_count=148, macro_f1=.95) for lang in ("pl", "en")}),
                centroid_baseline=dict(macro_f1=.8), incumbent=None, evaluation_sha256="a" * 64,
                governance_issues=[], semantic_leakage=dict(pairs_above_threshold=0,
                  threshold=settings.local_model_semantic_leakage_threshold),
                selective=decisions(296, 272, 263, threshold),
                panel_slices={"title.pl": decisions(148, 22, 22, .98), "title.en": decisions(148, 34, 34, .98),
                              "context.pl": decisions(148, 138, 137, threshold),
                              "context.en": decisions(148, 134, 126, threshold)})
  return settings, report


@pytest.mark.parametrize("section,change", [
  ("context.pl", dict(accepted_count=0, rejected_count=148)),
  ("context.pl", dict(coverage=True)),
  ("context.pl", dict(accepted_accuracy=1.0)),
  ("context.pl", dict(accepted_count=1, rejected_count=0, accepted_accuracy=1., coverage=1., confirmation_rate=0.)),
  ("title.en", dict(accepted_accuracy=.999999)),
  ("title.en", dict(confirmation_rate=0)),
  ("title.en", dict(accepted_count=34.0)),
  ("title.en", dict(accepted_urgent_discards=False)),
  ("selective", dict(accepted_count=271, rejected_count=25)),
  ("selective", dict(accepted_accuracy=1.0)),
])
def test_machine_panel_must_account_for_every_decision(section, change):
  from app.classifier_gate import classifier_gate, production_metrics_pass
  settings, report = panel_report()
  assert production_metrics_pass(settings, report, 296)
  target = report["selective"] if section == "selective" else report["panel_slices"][section]
  target.update(change)
  assert not classifier_gate(settings, report)["passed"]
  assert not production_metrics_pass(settings, report, 296)


def test_machine_panel_language_counts_match_frozen_examples():
  from app.classifier_gate import production_metrics_pass
  settings, report = panel_report()
  assert not production_metrics_pass(settings, report, 296, language_counts={"pl": 147, "en": 149})
  assert production_metrics_pass(settings, report, 296, language_counts={"pl": 148, "en": 148})
