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


def test_route_separates_lookup_from_fact_and_demands_every_exact_id():
  question = "Pokaż procedurę PL-A123."
  facts = "Pokaż koszt procedury PL-A123."
  docs = ["pl-a123 owner", "PL-A1234 price", "PL-A123-X details", "unrelated"]
  calls = []
  def lookup(q):
    calls.append(q)
    return q == question
  def grade(q, texts):
    calls.append((q, texts))
    return False

  assert review.route(question, [docs, []], lookup, grade) == ("abstain", [])
  assert calls == [question, (question, ["pl-a123 owner"])]
  calls.clear()
  assert review.route(facts, [docs[1:], docs], lookup, grade) == ("abstain", [])
  assert calls == [facts, (facts, ["pl-a123 owner"])]
  calls.clear()
  pair = "Give requirements PL-A123 and verification EN-B456"
  assert review.route(pair, [docs, ["EN-B456", *docs]], lookup, grade) == ("abstain", [])
  assert calls == [(pair, ["EN-B456", "pl-a123 owner"])]
  assert review.route("Which team?", [[], docs], lookup, lambda q, texts: True) == ("fallback", list(range(4)))


def test_lookup_does_not_choose_between_duplicate_records_or_missing_codes():
  question = "Show EN-D999"
  for docs in ([], ["EN-D999 v1", "EN-D999 v2"], ["EN-D999-X"]):
    assert review.route(question, [docs, []], lambda _: True, None) == ("abstain", [])


def test_routed_replay_validates_all_candidates_before_intent(tmp_path):
  packet(tmp_path, change={"tenant_id": "other"})
  with pytest.raises(ValueError, match="Ineligible"):
    review.replay(tmp_path, "base", "fallback", lookup=lambda _: pytest.fail("No access"))


def test_lookup_grader_gets_only_the_question(monkeypatch):
  calls = []
  def run(instruction, data):
    calls.append(data)
    return True
  monkeypatch.setattr(review, "_ask", run)
  assert review.lookup_only("Read PL-A123")
  assert calls == [{"question": "Read PL-A123"}]


def test_exact_lookup_cannot_hide_ambiguity_by_selecting_a_narrower_run():
  q = "Open EN-A123"
  one, two = "EN-A123 alpha", "EN-A123 beta"
  for batches in ([[one], [two]], [[one, two], [one]], [[one], [one, two]]):
    assert review.route(q, batches, lambda _: True, None) == ("abstain", [])
  assert review.route(q, [[one], [one]], lambda _: True, lambda *_: True) == ("primary", [0])


def test_lexical_replay_recovers_a_missing_id_and_preserves_fact_and_acl_checks(tmp_path):
  from hashlib import sha256
  packet(tmp_path)
  report = json.loads((tmp_path / "report.json").read_text())
  cases = json.loads((tmp_path / "cases.jsonl").read_text())
  doc = json.loads((tmp_path / "documents.jsonl").read_text())
  for denied in (False, True):
    items = [dict(doc, text="PL-A123 filing policy", acl_subjects=["user:x" if denied else "user:u"]),
             dict(doc, document_id="other", text="PL-A123-X pricing policy")]
    for name, rows in (("cases", [dict(cases, task="Read PL-A123")]), ("documents", items)):
      body = "".join(json.dumps(row) + "\n" for row in rows).encode()
      (tmp_path / f"{name}.jsonl").write_bytes(body)
      report[f"dataset_{name}_sha256"] = sha256(body).hexdigest()
    (tmp_path / "report.json").write_text(json.dumps(report))
    def run(intent, sufficient=False):
      return review.replay(tmp_path, "base", "base", grader=lambda *_: sufficient,
                           lookup=lambda _: intent, lexical=True)["all"]
    assert run(True, True)["supported"] == int(not denied)
    assert run(True)["missed"] == 1
    assert run(False, True)["missed"] == 1
    assert run(False)["missed"] == 1


def test_unqualified_topic_match_requires_domain_confirmation(tmp_path, monkeypatch):
  packet(tmp_path)
  seen = []
  def ask(instruction, data):
    seen.append((instruction, data))
    return len(seen) == 1
  monkeypatch.setattr(review, "_ask", ask)
  result = review.replay(tmp_path, "base", "fallback", grader=review.checked_judge,
                         lookup=lambda _: pytest.fail("No code"), lexical=True)
  assert result["all"]["missed"] == 1
  assert len(seen) == 2 and seen[0][0] != seen[1][0]
  assert seen[0][1] == seen[1][1]
  assert set(seen[1][1]) == {"question", "documents"}


def test_checked_fact_rejects_missing_exact_ids_before_grading(monkeypatch):
  monkeypatch.setattr(review, "_ask", lambda *_: pytest.fail("Missing record"))
  assert not review.checked_judge("Compare PL-A123 and EN-B456", ["PL-A123", "EN-B456-X"])


def test_checked_fact_requires_evidence_even_with_both_ids(monkeypatch):
  calls = []
  def ask(instruction, data):
    calls.append(data)
    return False
  monkeypatch.setattr(review, "_ask", ask)
  docs = ["PL-A123", "EN-B456"]
  assert not review.checked_judge("Compare PL-A123 and EN-B456", docs)
  assert len(calls) == 1 and calls[0]["documents"] == docs
