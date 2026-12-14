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
  for change in ({"coverage": 0.69}, {"accepted_accuracy": None},
                 {"accepted_accuracy": 0.89}, {"accepted_urgent_discards": 1}):
    result = review.screen({**metrics, **change})
    assert not result["passed"] and result["reasons"]
