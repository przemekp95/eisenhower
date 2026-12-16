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
    selected(), sufficient(), selected(), sufficient(), envelope({"supported": False}),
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
    assert send.call_count == 5


@pytest.mark.parametrize("verdict, reason", [
  ({"supported": True}, None), ({"supported": "yes"}, "reranker_unavailable"),
  ({"supported": True, "extra": 1}, "reranker_unavailable"), (TimeoutError(), "reranker_unavailable"),
])
def test_review_requires_strict_verdict(reviewed, verdict, reason):
  reviewed.generator.answer.return_value = generation("Zarząd.")
  with patch("urllib.request.OpenerDirector.open", side_effect=[
    selected(), sufficient(), verdict if isinstance(verdict, Exception) else envelope(verdict), envelope({"comparison": "compatible"}),
  ]) as send:
    result = reviewed.answer(QUESTION, SCOPE)
    assert result.no_answer_reason == reason
    assert result.answer == ("Zarząd." if not reason else None)
    assert send.call_count == (3 if reason else 4)


def test_removed_answer_stops_generation(reviewed):
  with patch("urllib.request.OpenerDirector.open", return_value=envelope({"evidence": []})):
    assert reviewed.answer(QUESTION, SCOPE).no_answer_reason == "no_retrieval_hits"
    reviewed.generator.answer.assert_not_called()


def test_extra_undeclared_clause_cannot_escape_review(reviewed):
  reviewed.generator.answer.return_value = generation("Zarząd. Adam płaci.", "Zarząd.")
  with patch("urllib.request.OpenerDirector.open", side_effect=[selected(), sufficient()]) as send:
    assert reviewed.answer(QUESTION, SCOPE).no_answer_reason == "invalid_citations"
    assert send.call_count == 2


def test_post_review_gets_exact_visible_excerpt_not_full_source(reviewed):
  text = "Maja signs. " + "A long appendix. " * 25
  reviewed.retriever.retrieve.return_value = [hit("decision", text, .9)]
  reviewed.generator.answer.return_value = generation("Maja.")
  with patch("urllib.request.OpenerDirector.open", side_effect=[
    envelope({"evidence": [{"source": 1, "quote": "Maja signs."}]}), sufficient(), envelope({"supported": True}),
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
    envelope(selection), sufficient(), envelope({"supported": True}), envelope({"comparison": "contradiction"}),
  ]) as send:
    result = reviewed.answer(question, SCOPE)
    assert result.no_answer_reason == "insufficient_context"
    assert result.answer is None and not result.citations
    support, veto = [json.loads(c.args[0].data) for c in send.call_args_list[2:]]
    assert conflict not in str(support)
    assert json.loads(veto["messages"][1]["content"]) == {
      "question": question, "answer": evidence, "excerpt": evidence, "other": conflict,
    }
  with patch("urllib.request.OpenerDirector.open", side_effect=[
    envelope(selection), sufficient(), envelope({"supported": False}),
  ]) as send:
    assert reviewed.answer(question, SCOPE).answer is None
    assert send.call_count == 3


def procedure(key, text, title="Returns RT-204"):
  doc = hit(key, text, .9)
  doc.title = title
  return doc


@pytest.mark.parametrize("role,visible", [
  ("what_it_covers", True), ("how_to_perform_it", True),
  ("where_or_whether_it_exists", False), ("unresolved", False),
])
def test_local_navigation_uses_exact_record_role_only_for_search(reviewed, role, visible):
  text = "Procedura RT-204 określa zasady zwrotów."
  question = "Gdzie jest procedura RT-204?"
  reviewed.retriever.retrieve.return_value = [
    procedure("suffix", "Procedura RT-204-A dotyczy rezerwacji.", "RT-204-A"),
    procedure("doc", text),
  ]
  with patch("urllib.request.OpenerDirector.open", side_effect=[
    envelope({"main_assertion": role}), envelope({"evidence": []}),
  ]) as send:
    result = reviewed.search(question, SCOPE)
    assert [c.excerpt for c in result["citations"]] == ([text] if visible else [])
    assert result["retrieval"].hit_count == int(visible)
    assert reviewed.answer(question, SCOPE).no_answer_reason == "no_retrieval_hits"
    assert send.call_count == 2
    lookup, answer = [json.loads(c.args[0].data) for c in send.call_args_list]
    assert json.loads(lookup["messages"][1]["content"]) == {"entry": text}
    assert json.loads(answer["messages"][1]["content"])["question"] == question


@pytest.mark.parametrize("text", [
  "Procedure RT-204", "Procedure RT-204:   ", "Procedure RT-204-A describes returns.",
  "Procedure RT-204 covers returns." + " " * 280 + "Withdrawn.",
])
def test_incomplete_or_clipped_procedure_cannot_authorize_search(reviewed, text):
  reviewed.retriever.retrieve.return_value = [procedure("doc", text)]
  with patch("urllib.request.OpenerDirector.open") as send:
    assert not reviewed.search("Where is procedure RT-204?", SCOPE)["citations"]
    send.assert_not_called()


def test_same_identifier_in_other_authorized_text_cannot_silently_disappear(reviewed):
  reviewed.retriever.retrieve.return_value = [
    procedure("doc", "Procedure RT-204 covers returns."),
    procedure("notice", "RT-204 has been withdrawn.", "Update"),
  ]
  with patch("urllib.request.OpenerDirector.open") as send:
    assert not reviewed.search("Where is the procedure RT-204?", SCOPE)["citations"]
    send.assert_not_called()


@pytest.mark.parametrize("bad", [{"role": "record"}, {"main_assertion": True},
  {"main_assertion": "what_it_covers", "more": True}, {"main_assertion": "valid"}])
def test_procedure_review_failure_is_distinct_from_no_hits(reviewed, bad):
  from app.rag.errors import RerankerUnavailable
  reviewed.retriever.retrieve.return_value = [procedure("doc", "Procedure RT-204 covers returns.")]
  with patch("urllib.request.OpenerDirector.open", return_value=envelope(bad)):
    with pytest.raises(RerankerUnavailable):
      reviewed.search("Where is procedure RT-204?", SCOPE)


@pytest.mark.parametrize("text", [
  "Procedura RT-204 będzie określała zasady najmu.",
  "Procedura RT-204 ma zostać wprowadzona za miesiąc.",
  "Procedure RT-204 will govern maintenance.",
  "Procedure RT-204 is scheduled for publication next month.",
  "Procedure RT-204 — DRAFT for comment.",
  "Procedura RT-204: projekt do konsultacji.",
])
def test_proposed_record_does_not_establish_availability(reviewed, text):
  reviewed.retriever.retrieve.return_value = [procedure("doc", text)]
  with patch("urllib.request.OpenerDirector.open") as send:
    assert not reviewed.search("Where is procedure RT-204?", SCOPE)["citations"]
    send.assert_not_called()


@pytest.mark.parametrize("text", [
  "Procedura RT-204 określa, kiedy wniosek będzie rozpatrzony.",
  "Procedure RT-204 explains when the refund will be issued.",
])
def test_future_action_inside_a_rule_is_not_a_future_procedure(reviewed, text):
  reviewed.retriever.retrieve.return_value = [procedure("doc", text)]
  with patch("urllib.request.OpenerDirector.open", return_value=envelope({"main_assertion": "what_it_covers"})):
    result = reviewed.search("Where is procedure RT-204?", SCOPE)
    assert [c.excerpt for c in result["citations"]] == [text]


@pytest.mark.parametrize(("title", "text"), [
  ("Withdrawn procedure RT-204", "Procedure RT-204 covers returns."),
  ("Projekt procedury RT-204", "Procedura RT-204 reguluje zwroty."),
  ("RT-204 [DRAFT]", "Procedure RT-204 covers returns."),
  ("Procedura RT-204 — wycofana", "Procedura RT-204 reguluje zwroty."),
  ("Returns RT-204", "Procedure RT-204: Procedure RT-205 covers returns."),
  ("Zwroty RT-204", "Procedura RT-204.\nProcedura RT-205 reguluje zwroty."),
])
def test_navigation_rejects_conflicting_title_status_or_second_heading(reviewed, title, text):
  reviewed.retriever.retrieve.return_value = [procedure("doc", text, title)]
  with patch("urllib.request.OpenerDirector.open", return_value=envelope({"main_assertion": "what_it_covers"})):
    assert not reviewed.search("Where is procedure RT-204?", SCOPE)["citations"]


def test_an_inline_reference_does_not_change_the_procedure_heading(reviewed):
  text = "Procedure RT-204 covers returns. Follow procedure RT-205 for complaints."
  reviewed.retriever.retrieve.return_value = [procedure("doc", text)]
  with patch("urllib.request.OpenerDirector.open", return_value=envelope({"main_assertion": "what_it_covers"})):
    assert reviewed.search("Where is procedure RT-204?", SCOPE)["citations"][0].excerpt == text


@pytest.mark.parametrize("question,text,quote,asked,source,accepted", [
  ("Who closed the shop?", "Nora shut the shop first.", "Nora", "nonsequential", "nonsequential", True),
  ("What did Ada buy last week?", "At the beginning of the previous week Ada bought a book.",
   "a book", "nonsequential", "nonsequential", True),
  ("Who opened the concert?", "Eva closed the concert. The door opened at noon.", "Eva", "opening", "closing", False),
  ("Kto otwierał koncert?", "Ewa zamykała koncert. Drzwi otwierano o ósmej.", "Ewa", "opening", "closing", False),
])
def test_ambiguous_position_review_sees_selected_quote_and_preview(reviewed, question, text, quote, asked, source, accepted):
  reviewed.retriever.retrieve.return_value = [hit("doc", text, .9)]
  evidence = {"evidence": [{"source": 1, "quote": quote}]}
  decision = dict(requested_position=asked, source_position=source, answers_question=True, supported=True)
  with patch("urllib.request.OpenerDirector.open", side_effect=[envelope(evidence), sufficient(), envelope(decision)]) as send:
    assert bool(reviewed.search(question, SCOPE)["citations"]) is accepted
    assert send.call_count == 3
    body = json.loads(send.call_args.args[0].data)
    assert json.loads(body["messages"][1]["content"]) == {"question": question, "answer": quote, "excerpt": text}


def sufficient():
  return envelope({"sufficient": True})


def insufficient():
  return envelope({"sufficient": False})
