"""Exercise the same factory and knowledge methods used by the HTTP composition."""
from dataclasses import replace
from io import BytesIO
import json
from unittest.mock import Mock, patch

import pytest

from app.config import load_settings
from app.rag import bootstrap
from app.generation.models import KnowledgeAnswerOutput
from test_rag_application import knowledge_result
from test_evidence_retriever import hit, SCOPE, QUESTION, APPROVED, DRAFT
from test_rag_bootstrap import FakeMongo, FakeQdrant, Fallback


def settings():
  return load_settings({"RAG_KNOWLEDGE_REVIEW": "local", "RAG_RETRIEVAL_ENABLED": "true",
                        "RAG_RETRIEVAL_STRATEGY": "dense-v1", "QDRANT_URL": "http://qdrant:6333"})


def test_review_requires_explicit_development_configuration():
  assert load_settings({}).rag_knowledge_review == "off"
  assert settings().rag_knowledge_review == "local"
  with pytest.raises(ValueError, match="RAG_KNOWLEDGE_REVIEW"):
    replace(settings(), app_env="production", auth_mode="oidc")
  with pytest.raises(ValueError, match="RAG_KNOWLEDGE_REVIEW"):
    load_settings({"RAG_KNOWLEDGE_REVIEW": "typo"})
  with pytest.raises(ValueError, match="RAG_KNOWLEDGE_REVIEW"):
    load_settings({"RAG_KNOWLEDGE_REVIEW": "local"})


@pytest.fixture
def reviewed(monkeypatch):
  base = Mock()
  base.retrieve.return_value = [hit("draft", DRAFT, .9), hit("decision", APPROVED, .8)]
  monkeypatch.setattr(bootstrap, "CanonicalRetriever", lambda *a, **k: base)
  service = bootstrap.build_rag_service(settings(), Fallback(), qdrant_client=FakeQdrant(), mongo_client=FakeMongo())
  service.generator = Mock()
  return service


def generation(answer, statement=None):
  ids = ["chunk-decision"]
  output = KnowledgeAnswerOutput(
    status="answered", answer=answer, citations=ids, no_answer_reason="none",
    claims=[dict(statement=statement or answer, citation_ids=ids)],
  )
  return knowledge_result(output).model_copy(update={"context_chunk_ids": ids})


def envelope(content):
  return BytesIO(json.dumps({"model": "Qwen4-35B-A3B-Gufo", "choices": [
    {"finish_reason": "stop", "message": {"content": json.dumps(content)}}]}).encode())


def selected():
  return envelope({"evidence": [{"source": 2, "quote": APPROVED}]})


def test_search_selection_and_answer_veto_are_independent_of_classifier(reviewed):
  reviewed.generator.answer.return_value = generation("Zarząd zatwierdza i publikuje regulamin.")
  with patch("urllib.request.OpenerDirector.open", side_effect=[
    selected(), selected(), envelope({"supported": False}),
  ]) as send:
    assert [c.document_id for c in reviewed.search(QUESTION, SCOPE)["citations"]] == ["decision"]
    result = reviewed.answer(QUESTION, SCOPE)
    assert result.no_answer_reason == "insufficient_context"
    assert result.answer is None and not result.claims and not result.citations
    assert [h.text for h in reviewed.generator.answer.call_args.args[0].context] == [APPROVED]
    payload = json.loads(send.call_args.args[0].data)
    assert json.loads(payload["messages"][1]["content"]) == {
      "question": QUESTION, "answer": "Zarząd zatwierdza i publikuje regulamin.", "excerpt": APPROVED,
    }
    reviewed.generator.generate.side_effect = RuntimeError("classifier reached")
    with pytest.raises(RuntimeError, match="classifier reached"):
      reviewed.analyze(QUESTION, SCOPE)
    assert send.call_count == 3


@pytest.mark.parametrize("verdict, reason", [
  ({"supported": True}, None), ({"supported": "yes"}, "reranker_unavailable"),
  ({"supported": True, "extra": 1}, "reranker_unavailable"), (TimeoutError(), "reranker_unavailable"),
])
def test_review_requires_strict_verdict(reviewed, verdict, reason):
  reviewed.generator.answer.return_value = generation("Zarząd.")
  with patch("urllib.request.OpenerDirector.open", side_effect=[
    selected(), verdict if isinstance(verdict, Exception) else envelope(verdict), envelope({"conflict": False}),
  ]) as send:
    result = reviewed.answer(QUESTION, SCOPE)
    assert result.no_answer_reason == reason
    assert result.answer == ("Zarząd." if not reason else None)
    assert send.call_count == (2 if reason else 3)


def test_removed_answer_stops_generation(reviewed):
  with patch("urllib.request.OpenerDirector.open", return_value=envelope({"evidence": []})):
    assert reviewed.answer(QUESTION, SCOPE).no_answer_reason == "no_retrieval_hits"
    reviewed.generator.answer.assert_not_called()


def test_extra_undeclared_clause_cannot_escape_review(reviewed):
  reviewed.generator.answer.return_value = generation("Zarząd. Adam płaci.", "Zarząd.")
  with patch("urllib.request.OpenerDirector.open", side_effect=[selected()]) as send:
    assert reviewed.answer(QUESTION, SCOPE).no_answer_reason == "invalid_citations"
    assert send.call_count == 1


def test_post_review_gets_exact_visible_excerpt_not_full_source(reviewed):
  text = "Maja signs. " + "A long appendix. " * 25
  reviewed.retriever.retrieve.return_value = [hit("decision", text, .9)]
  reviewed.generator.answer.return_value = generation("Maja.")
  with patch("urllib.request.OpenerDirector.open", side_effect=[
    envelope({"evidence": [{"source": 1, "quote": "Maja signs."}]}), envelope({"supported": True}),
  ]) as send:
    result = reviewed.answer("Who signs?", SCOPE, language="en")
    preview = result.citations[0].excerpt
    assert len(preview) == 280 and preview == text[:280]
    body = json.loads(send.call_args.args[0].data)
    assert json.loads(body["messages"][1]["content"])["excerpt"] == preview


def test_discarded_passage_can_veto_but_cannot_supply_missing_support(reviewed):
  question = "Who alone approves a refund?"
  evidence = "Only Iga approves a refund."
  conflict = "Only Adam approves a refund."
  reviewed.retriever.retrieve.return_value = [hit("decision", evidence, .9), hit("other", conflict, .8)]
  reviewed.generator.answer.return_value = generation(evidence)
  selection = {"evidence": [{"source": 1, "quote": evidence}]}
  with patch("urllib.request.OpenerDirector.open", side_effect=[
    envelope(selection), envelope({"supported": True}), envelope({"conflict": True}),
  ]) as send:
    result = reviewed.answer(question, SCOPE)
    assert result.no_answer_reason == "insufficient_context"
    assert result.answer is None and not result.citations
    support, veto = [json.loads(c.args[0].data) for c in send.call_args_list[1:]]
    assert conflict not in str(support)
    assert json.loads(veto["messages"][1]["content"]) == {
      "question": question, "answer": evidence, "other_passages": [conflict],
    }
  with patch("urllib.request.OpenerDirector.open", side_effect=[
    envelope(selection), envelope({"supported": False}),
  ]) as send:
    assert reviewed.answer(question, SCOPE).answer is None
    assert send.call_count == 2
