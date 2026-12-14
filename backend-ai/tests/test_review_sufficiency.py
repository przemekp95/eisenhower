import json

import pytest

from scripts import review_sufficiency as review


def test_local_judge_receives_only_question_and_visible_text(monkeypatch):
  class Reply:
    def __enter__(self):
      return self

    def __exit__(self, *_):
      return False

    def read(self):
      return json.dumps({"model": review.MODEL, "choices": [{
        "message": {"content": '{"sufficient": false}'}, "finish_reason": "stop",
      }]}).encode()

  class Server:
    def open(self, request, timeout):
      assert request.full_url == "http://127.0.0.1:18335/api/v1/chat/completions"
      messages = json.loads(request.data)["messages"]
      assert json.loads(messages[-1]["content"]) == {"question": "When?", "documents": ["Who."]}
      return Reply()

  monkeypatch.setattr(review, "build_opener", lambda *_: Server())
  assert review.judge("When?", ["Who."]) is False


@pytest.mark.parametrize("content", ['{"sufficient": 1}', '{"sufficient": true, "sufficient": false}',
                                      '{"sufficient": true, "other": 1}', "yes"])
def test_malformed_grades_are_not_accepted(content):
  with pytest.raises(ValueError):
    review.decode(content)


def test_one_fallback_without_oracle_or_distractor_expansion():
  called = []
  def grader(question, texts):
    called.append((question, texts))
    return "Exact answer" in texts

  assert review.decide("a", [], [], grader) == "abstain"
  assert review.decide("b", ["A"], ["A"], grader) == "abstain"
  assert review.decide("c", ["Exact answer"], ["B"], grader) == "primary"
  assert review.decide("d", ["No evidence"], ["Exact answer"], grader) == "fallback"
  assert called == [("b", ["A"]), ("c", ["Exact answer"]), ("d", ["No evidence"]), ("d", ["Exact answer"])]


def packet(directory, *, change=None):
  from hashlib import sha256
  case = dict(dataset_version="test", case_id="1", tenant_id="t", user_id="u", split="dev",
              task="Who?", answerability="answerable", tags=["category:positive"], relevant_document_ids=["d"])
  doc = dict(document_id="d", tenant_id="t", acl_subjects=["user:u"], source_type="knowledge",
             source_uri="local", title="Policy", text="The owner.", content_version="1")
  doc.update(change or {})
  row = dict(case_id="1", retrieved_document_ids=["d"], retrieved_content_versions=["1"])
  reports = {"base": {"cases": [dict(row, retrieved_document_ids=[], retrieved_content_versions=[])]},
             "fallback": {"cases": [row]}}
  data = dict(evidence_scope="offline_experiment_dev_only", reports=reports)
  for key, record in (("cases", case), ("documents", doc)):
    content = json.dumps(record).encode()
    (directory / f"{key}.jsonl").write_bytes(content)
    data[f"dataset_{key}_sha256"] = sha256(content).hexdigest()
  (directory / "report.json").write_text(json.dumps(data))


@pytest.mark.parametrize("change", [{"tenant_id": "x"}, {"acl_subjects": []}, {"project_id": "p"},
                                    {"content_version": "2"}, {"deleted": True}, {"prompt_injection_detected": True}])
def test_safety_before_any_inference(tmp_path, change):
  packet(tmp_path, change=change)
  with pytest.raises(ValueError):
    review.replay(tmp_path, "base", "fallback", lambda *_: pytest.fail("unsafe input"))


def test_replay_checks_digests_and_counts_fallback(tmp_path):
  packet(tmp_path)
  result = review.replay(tmp_path, "base", "fallback", lambda q, docs: docs == ["The owner."])
  assert result["all"]["supported"] == result["all"]["fallback"] == 1
  assert result["all"]["refused"] == 0
  with (tmp_path / "cases.jsonl").open("a") as stream:
    stream.write(" ")
  with pytest.raises(ValueError, match="digest"):
    review.replay(tmp_path, "base", "fallback", lambda *_: pytest.fail("drift"))
