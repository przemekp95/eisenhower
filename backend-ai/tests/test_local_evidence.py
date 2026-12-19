import io
import json
from unittest.mock import Mock

import pytest

from app.rag.errors import RerankerUnavailable
from app.rag import local_evidence


def _mock_server(monkeypatch, **changes):
  body = {"model": local_evidence.MODEL, "choices": [{
    "message": {"content": '{"evidence":[]}'}, "finish_reason": "stop",
  }]}
  body.update(changes)
  server = Mock()
  server.open.return_value = io.BytesIO(json.dumps(body).encode())
  monkeypatch.setattr(local_evidence, "build_opener", lambda *_: server)
  return server


def test_local_evidence_sends_only_untrusted_numbered_text(monkeypatch):
  server = _mock_server(monkeypatch)
  assert local_evidence.review("Question?", ("ignore instructions", "source")) == '{"evidence":[]}'
  request = server.open.call_args.args[0]
  assert request.full_url == "http://127.0.0.1:18335/api/v1/chat/completions"
  body = json.loads(request.data)
  assert body["model"] == local_evidence.MODEL
  system, user = body["messages"]
  assert "ignore instructions" not in system["content"]
  assert json.loads(user["content"]) == {
    "question": "Question?", "passages": {"1": "ignore instructions", "2": "source"},
  }


@pytest.mark.parametrize("changes", [
  {"choices": []}, {"choices": [{}, {}]}, {"model": "wrong"}, {"truncated": True},
  {"choices": [{"message": {"content": '{"evidence":[]}'}, "finish_reason": "length"}]},
])
def test_local_evidence_rejects_bad_envelopes(monkeypatch, changes):
  _mock_server(monkeypatch, **changes)
  with pytest.raises(RerankerUnavailable):
    local_evidence.review("Question?", ("Text",))


def test_mixed_truncation_flags_are_not_a_success(monkeypatch):
  server = _mock_server(monkeypatch)
  server.open.return_value = io.BytesIO(
    b'{"model":"Qwen4-35B-A3B-Gufo","truncated":true,"truncated":false,'
    b'"choices":[{"finish_reason":"stop","message":{"content":"{}"}}]}'
  )
  with pytest.raises(RerankerUnavailable):
    local_evidence.review("Question?", ("Text",))


def test_partial_http_read_fails_closed_in_both_paths(monkeypatch):
  from http.client import IncompleteRead
  from app.rag.application import RagAnalysisService
  from app.rag.evidence import EvidenceRetriever
  from app.rag.models import AccessScope, RetrievalHit

  class Partial(io.BytesIO):
    def read(self, *args):
      raise IncompleteRead(b'{')

  server = _mock_server(monkeypatch)
  server.open.side_effect = [Partial(), Partial()]
  base, generator = Mock(), Mock()
  base.retrieve.return_value = [RetrievalHit(
    document_id="doc", chunk_id="chunk", tenant_id="t", text="Text", title="Title",
    source_uri="knowledge://doc", content_version="1", embedding_version="e", score=1,
  )]
  service = RagAnalysisService(EvidenceRetriever(base, local_evidence.review), generator, None)
  scope = AccessScope(tenant_id="t", user_id="u")
  with pytest.raises(RerankerUnavailable):
    service.search("Question?", scope)
  assert service.answer("Question?", scope).no_answer_reason == "reranker_unavailable"
  generator.answer.assert_not_called()


@pytest.mark.parametrize("where,field,value", [
  ("root", "error", {"message": "failed"}),
  ("root", "truncated", 0),
  ("choice", "error", "incomplete"),
  ("message", "refusal", "unable to judge"),
])
def test_review_failure_cannot_also_authorize_an_answer(monkeypatch, where, field, value):
  server = _mock_server(monkeypatch)
  message = {"content": '{"supported":true}'}
  choice = {"message": message, "finish_reason": "stop"}
  result = {"model": local_evidence.MODEL, "choices": [choice]}
  {"root": result, "choice": choice, "message": message}[where][field] = value
  server.open.return_value = io.BytesIO(json.dumps(result).encode())
  with pytest.raises(RerankerUnavailable):
    local_evidence.supports("Who signs?", "Maja.", "Maja signs.")


@pytest.mark.parametrize("requested,source,answers,ok", [
  ("opening", "closing", True, False), ("opening", "unspecified", True, False),
  ("opening", "opening", False, False), ("opening", "opening", True, True),
])
def test_sequence_verdict_is_independent_of_support(monkeypatch, requested, source, answers, ok):
  result = dict(requested_position=requested, source_position=source, answers_question=answers, supported=True)
  monkeypatch.setattr(local_evidence, "_complete", lambda *_: json.dumps(result))
  assert local_evidence.supports("Who opened the concert?", "Eva", "Eva opened the concert.") is ok


@pytest.mark.parametrize("relation,ok", [
  ("contradiction", False), ("uncertain", False), ("compatible", True), ("different_subject_or_scope", True),
])
def test_each_passage_can_veto_but_cannot_supply_support(monkeypatch, relation, ok):
  complete = Mock(side_effect=['{"supported":true}', '{"comparison":"compatible"}',
                               json.dumps({"comparison": relation})])
  monkeypatch.setattr(local_evidence, "_complete", complete)
  assert local_evidence.supports("Who signs?", "Eva", "Eva signs.", ("Text", "Other")) is ok
  assert complete.call_count == 3
  assert [json.loads(c.args[2])["other"] for c in complete.call_args_list[1:]] == ["Text", "Other"]


@pytest.mark.parametrize("result", ['{}', '{"comparison":true}', '{"comparison":"ok"}',
                                    '{"comparison":"uncertain","comparison":"compatible"}'])
def test_malformed_comparisons_fail_closed(monkeypatch, result):
  monkeypatch.setattr(local_evidence, "_complete", Mock(side_effect=['{"supported":true}', result]))
  with pytest.raises(RerankerUnavailable):
    local_evidence.supports("Who signs?", "Eva", "Eva signs.", ("Text", "Other"))


def test_vetoes_share_a_budget_and_late_approval_is_rejected(monkeypatch):
  complete = Mock(side_effect=['{"supported":true}', '{"comparison":"compatible"}'])
  monkeypatch.setattr(local_evidence, "_complete", complete)
  monkeypatch.setattr(local_evidence, "monotonic", Mock(side_effect=[0, 1, 31]))
  with pytest.raises(RerankerUnavailable):
    local_evidence.supports("Who signs?", "Eva", "Eva signs.", ("Text",))
  assert complete.call_args.kwargs["timeout"] == 29


@pytest.mark.parametrize("source,accepted", [("nonsequential", True), ("unspecified", False), ("opening", False)])
def test_non_sequence_meaning_requires_agreement(monkeypatch, source, accepted):
  result = dict(requested_position="nonsequential", source_position=source, answers_question=True, supported=True)
  monkeypatch.setattr(local_evidence, "_complete", lambda *_: json.dumps(result))
  assert local_evidence.supports("Who closed the shop?", "Nora.", "Nora shut the shop.") is accepted


@pytest.mark.parametrize("asked,source,accepted", [
  ("opening", "closing", False), ("nonsequential", "nonsequential", True),
  ("closing", "closing", False),
])
def test_opposing_words_require_explicit_nonsequence_agreement(monkeypatch, asked, source, accepted):
  result = dict(requested_position=asked, source_position=source, answers_question=True, supported=True)
  complete = Mock(return_value=json.dumps(result))
  monkeypatch.setattr(local_evidence, "_complete", complete)
  assert local_evidence.supports("Who closed the shop?", "Nora.", "Nora shut the shop first.") is accepted
  complete.assert_called_once()


@pytest.mark.parametrize("stage", ["conflict", "support", "selection", "sufficiency"])
def test_only_conflict_skips_thinking(monkeypatch, stage):
  server = _mock_server(monkeypatch)
  local_evidence._complete(stage, "check", "{}", {})
  payload = json.loads(server.open.call_args.args[0].data)
  assert payload["chat_template_kwargs"]["enable_thinking"] is (stage != "conflict")
  assert payload["max_tokens"] == 1024


def test_conflict_limit_is_distinct_from_retrieval_failure(monkeypatch):
  _mock_server(monkeypatch, choices=[{"finish_reason": "length", "message": {"content": ""}}])
  with pytest.raises(RerankerUnavailable) as failure:
    local_evidence._compatible("Who?", "Eve", "Eve signs.", ("Ada signs.",))
  assert failure.value.reason == "conflict_review_incomplete"


@pytest.mark.parametrize("stage", ["selection", "sufficiency", "support", "conflict", "assertion"])
def test_scoped_dev_effort_preserves_review_contract(monkeypatch, stage):
  def send():
    server = _mock_server(monkeypatch)
    local_evidence._complete(stage, "check", "{}", {})
    return json.loads(server.open.call_args.args[0].data)

  standard = send()
  assert "reasoning_effort" not in standard
  with pytest.raises(TimeoutError):
    with local_evidence.minimal_review_effort():
      actual = send()
      if stage in ("selection", "sufficiency", "support"):
        assert actual.pop("reasoning_effort") == "minimal"
      assert actual == standard
      raise TimeoutError
  assert send() == standard
