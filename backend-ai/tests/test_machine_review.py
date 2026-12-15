import json
import pytest

from scripts import machine_review as review


def test_binding_and_strict_output():
  rows = [{"id": "a", "task": "A", "context": "B", "quadrant": 3},
          {"id": "b", "task": "C", "context": "D"}]
  assert "quadrant" not in review.prompt(rows)
  assert review.decode('{"2":1,"1":0}', 2) == [0, 1]
  for raw in ('{"1":0}', '{"1":true,"2":3}', '{"1":0,"1":1,"2":2}', '{"1":0,"2":4}', '[]'):
    with pytest.raises(ValueError):
      review.decode(raw, 2)


def test_machine_ties_and_checkpoint(tmp_path):
  rows = [{"id": str(i), "task": "text", "context": str(i)} for i in range(3)]
  def ask(model, batch):
    return [int(row["id"]) for row in batch]
  votes = review.collect(rows, tmp_path, ask)
  assert review.collect(rows, tmp_path, None) == votes
  assert review.majority([0, 1, 2]) is None
  assert review.majority([0, 1, 0]) == 0
  assert not any("quadrant" in json.loads(p.read_text()) for p in tmp_path.glob("*.json"))
  with pytest.raises(ValueError):
    review.collect(rows[:-1], tmp_path, None)


def test_report_preserves_abstentions_and_keeps_model_votes_out_of_human_gate():
  rows = [{"id": str(i), "language": "pl"} for i in range(4)]
  votes = {m: dict(zip("0123", [0, 1, 2, i])) for i, m in enumerate(review.MODELS)}
  report = review.summarize(rows, votes)
  assert report["unresolved"] == ["3"]
  assert report["support"] == 3
  assert report["production_eligible"] is False
  assert report["labels"]["3"] is None
  assert "examples" not in report and "governance" not in report


def test_machine_review_cannot_be_frozen_or_pass_production_admission():
  from app.evaluation import evaluation_governance_issues
  from scripts.measure_annotation_agreement import parse_decisions

  rows = [{"id": str(i), "language": "en"} for i in range(4)]
  votes = {m: dict(zip("0123", range(4))) for m in review.MODELS}
  report = review.summarize(rows, votes)
  assert report["unanimous"] == 4
  assert evaluation_governance_issues(report, profile="production")
  with pytest.raises(ValueError):
    parse_decisions(json.dumps(report).encode(), "machine")


def test_local_request_contains_only_blind_fields(monkeypatch):
  from io import BytesIO

  class Server:
    def open(self, request, timeout):
      assert request.full_url == "http://127.0.0.1:18335/api/v1/chat/completions"
      assert timeout > 0
      body = json.loads(request.data)
      assert len(body["messages"]) == 1
      assert "do-not-share" not in body["messages"][0]["content"]
      return BytesIO(json.dumps({
        "model": body["model"], "choices": [{"message": {"content": '{"1":2}'}}],
      }).encode())

  monkeypatch.setattr(review, "build_opener", lambda *_: Server())
  assert review.ask(review.MODELS[0], [{
    "task": "Title", "context": "Text", "id": "do-not-share", "prediction": "do-not-share",
  }]) == [2]


def test_refuse_missing_local_models(monkeypatch):
  from io import BytesIO

  class Server:
    def open(self, request, timeout):
      assert request.full_url == "http://127.0.0.1:18335/api/v1/models"
      return BytesIO(b'{"data":[{"id":"Gemma4-26B","downloaded":false}]}')

  monkeypatch.setattr(review, "build_opener", lambda *_: Server())
  with pytest.raises(ValueError, match="installed"):
    review.require_installed()


def test_machine_score_does_not_create_or_train_a_missing_model(tmp_path):
  with pytest.raises(FileNotFoundError):
    review.score([], {}, tmp_path)
  assert not list(tmp_path.iterdir())


def test_truncated_reasoning_retries_same_input_once_with_more_room(monkeypatch):
  from io import BytesIO

  calls = []
  class Server:
    def open(self, request, timeout):
      body = json.loads(request.data)
      calls.append(body)
      choice = {"message": {"content": None}, "finish_reason": "length"} if len(calls) == 1 else {
        "message": {"content": '{"1":0}'}, "finish_reason": "stop",
      }
      return BytesIO(json.dumps({"model": body["model"], "choices": [choice]}).encode())

  monkeypatch.setattr(review, "build_opener", lambda *_: Server())
  assert review.ask(review.MODELS[2], [{"task": "Title", "context": "Text"}]) == [0]
  assert len(calls) == 2 and calls[0]["messages"] == calls[1]["messages"]
  assert calls[1]["max_tokens"] > calls[0]["max_tokens"]
  assert calls[1]["reasoning_effort"] == "low"


def test_machine_screen_requires_coverage_quality_and_safe_discards():
  metrics = {"coverage": 0.7, "accepted_accuracy": 0.9, "accepted_urgent_discards": 0}
  assert review.screen(metrics) == {"passed": True, "reasons": []}
  for change in ({"coverage": 0.59}, {"accepted_accuracy": None},
                 {"accepted_accuracy": 0.89}, {"accepted_urgent_discards": 1}):
    result = review.screen({**metrics, **change})
    assert not result["passed"] and result["reasons"]


def test_supplemental_pool_is_unique_bilingual_and_disjoint():
  from collections import Counter
  from app.evaluation import normalize_text
  from app.local_model import context_supplement

  rows = review.load_jsonl(review.CHALLENGE)
  base = review.load_jsonl(review.POOL)
  assert Counter(r["language"] for r in rows) == {"pl": 40, "en": 40}
  assert len({r["id"] for r in base + rows}) == len(base) + len(rows)
  assert all(set(r) == {"id", "task", "context", "language"} for r in rows)
  titles = {normalize_text(r["task"]) for r in rows}
  assert len(titles) == len(rows)
  assert titles.isdisjoint(normalize_text(r["task"]) for r in base)
  training = json.loads((review.POOL.parents[2] / "data/training_data.json").read_text())
  assert titles.isdisjoint(normalize_text(r["text"].splitlines()[0]) for r in training + context_supplement())


def test_machine_score_uses_runtime_decision_before_rounding(tmp_path, monkeypatch):
  from app.local_model import LocalMiniLMClassifier, LocalPrediction

  model = LocalMiniLMClassifier
  (tmp_path / "local_minilm_current.json").write_text(json.dumps({"generation_id": "test"}))
  monkeypatch.setattr(model, "_load_artifacts", lambda self: None)
  monkeypatch.setattr(model, "status", lambda self: {"name": "fixture"})
  monkeypatch.setattr(model, "predict_many", lambda *_args, **_kwargs: [
    LocalPrediction(3, 0.8, [0.1, 0.05, 0.05, 0.8], [], requires_confirmation=True),
  ])
  row = dict(id="x", task="Review", context="Urgent", language="en")
  result = review.score([row], {"x": 0}, tmp_path)
  assert result["all"]["selective"]["accepted_count"] == 0
  assert result["all"]["selective"]["accepted_urgent_discards"] == 0
  assert result["title_only"]["all"]["sample_count"] == 1


def test_machine_verdict_requires_matching_artifacts_and_every_slice():
  def metrics():
    return {"machine_screen": {"passed": True, "reasons": []}}
  first = dict(pointer_sha256="a", all=metrics(), pl=metrics(), en=metrics())
  second = dict(pointer_sha256="a", all=metrics(), pl=metrics(), en=metrics())
  first["title_only"] = second["title_only"] = dict(all=metrics(), pl=metrics(), en=metrics())
  assert review.verdict(first, second)["passed"]
  assert not review.verdict(first, {"pointer_sha256": "a"})["passed"]
  second["en"] = {"machine_screen": {"passed": False, "reasons": ["unsafe_urgent_discard"]}}
  assert review.verdict(first, second)["failures"] == {"challenge.en": ["unsafe_urgent_discard"]}
  del second["en"]
  assert not review.verdict(first, second)["passed"]
  second["pointer_sha256"] = "b"
  with pytest.raises(ValueError, match="artifact"):
    review.verdict(first, second)


def test_replay_checks_both_pools_without_requests_or_overwrites(tmp_path, monkeypatch):
  import sys
  for pool, directory in [(review.POOL, tmp_path), (review.CHALLENGE, tmp_path / "challenge")]:
    review.collect(review.load_jsonl(pool), directory, lambda model, batch: [0] * len(batch))
  def fake_score(rows, labels, artifact):
    assert set(labels) == {row["id"] for row in rows}
    metrics = {k: {"machine_screen": {"passed": True}} for k in ("all", "en", "pl")}
    return dict(pointer_sha256="hash", title_only=metrics, **metrics)

  monkeypatch.setattr(review, "score", fake_score)
  monkeypatch.setattr(review, "require_installed", lambda: pytest.fail("network access"))
  monkeypatch.setattr(sys, "argv", ["machine_review", str(tmp_path), "artifact", "--output", "again.json"])
  review.main()
  report = json.loads((tmp_path / "again.json").read_text())
  assert report["support"] == 240 and report["challenge"]["support"] == 80
  assert report["production_eligible"] is False
  assert report["classifiers"][0]["machine_verdict"]["passed"]
  with pytest.raises(SystemExit):
    review.main()


def test_machine_verdict_cannot_hide_weak_default_behind_context():
  passed = {"machine_screen": {"passed": True, "reasons": []}}
  slices = {key: passed for key in ("all", "pl", "en")}
  candidate = dict(pointer_sha256="hash", **slices, title_only=dict(slices))
  candidate["title_only"]["pl"] = {"machine_screen": {"passed": False, "reasons": ["weak"]}}
  assert review.verdict(candidate, candidate)["failures"] == {
    "primary.title_only.pl": ["weak"], "challenge.title_only.pl": ["weak"],
  }


def test_bad_repeat_is_not_saved_and_resume_only_requests_missing_pass(tmp_path):
  rows = [{"id": str(i), "task": "text", "context": str(i)} for i in range(3)]
  calls = []
  def reviewer(model, batch):
    calls.append(model)
    if len(calls) == 4:
      return [True] * len(batch)
    return [0] * len(batch)
  with pytest.raises(ValueError, match="Invalid review checkpoint"):
    review.collect_panel(rows, tmp_path, reviewer)
  assert len(list(tmp_path.glob("machine-*.json"))) == 3
  _, repeats = review.collect_panel(rows, tmp_path, reviewer)
  assert len(calls) == 6 and repeats[0] == repeats[1]
