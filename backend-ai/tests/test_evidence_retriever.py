import json
from unittest.mock import Mock

import pytest

from app.generation.models import KnowledgeAnswerResult
from app.rag.evidence import EvidenceRetriever
from app.rag.application import RagAnalysisService
from app.rag.errors import RerankerUnavailable
from app.rag.hybrid import CandidateScopeViolation, InvalidCandidateSet
from app.rag.models import AccessScope, RetrievalHit


SCOPE = AccessScope(tenant_id="t", user_id="u", project_ids=["p"])
QUESTION = "Kto zatwierdza regulamin?"
DRAFT = "Sekretarz redaguje regulamin."
APPROVED = "Regulamin zatwierdza zarząd."


def hit(key, text, score):
  return RetrievalHit(
    document_id=key, chunk_id="chunk-" + key, tenant_id="t", project_id="p",
    source_uri="knowledge://" + key, content_version="v2", embedding_version="e",
    text=text, score=score, title="Private title",
  )


def service(response, hits=None):
  base, review, generator = Mock(), Mock(), Mock()
  base.retrieve.return_value = hits if hits is not None else [
    hit("draft", DRAFT, 0.9), hit("decision", APPROVED, 0.8),
  ]
  review.return_value = response
  return RagAnalysisService(EvidenceRetriever(base, review), generator, None), review, generator


def test_only_verified_passages_reach_search_and_generation():
  app, review, generator = service(json.dumps({"evidence": [{"source": 2, "quote": APPROVED}]}))
  result = app.search(QUESTION, SCOPE)
  assert [c.document_id for c in result["citations"]] == ["decision"]
  assert result["retrieval"].top_score == 0.8
  review.assert_called_once_with(QUESTION, (DRAFT, APPROVED))
  generator.answer.return_value = KnowledgeAnswerResult(
    output={
      "status": "answered", "answer": "zarząd", "no_answer_reason": "none",
      "claims": [{"statement": "zarząd", "citation_ids": ["chunk-decision"]}],
      "citations": ["chunk-decision"],
    },
    context_chunk_ids=["chunk-decision"], execution_id="a" * 64, prompt_id="knowledge-answer",
    prompt_version="1.0.0", language="pl", model_id="test", model_revision="dev",
    schema_version="1.0.0", input_tokens=50,
  )
  answer = app.answer(QUESTION, SCOPE, language="pl")
  assert answer.answer == "zarząd"
  assert [c.excerpt for c in answer.citations] == [APPROVED]
  assert [h.text for h in generator.answer.call_args.args[0].context] == [APPROVED]


def test_empty_decision_abstains_in_both_paths_without_calling_generator():
  app, _, generator = service('{"evidence":[]}')
  assert app.search(QUESTION, SCOPE)["citations"] == []
  assert app.answer(QUESTION, SCOPE).no_answer_reason == "no_retrieval_hits"
  generator.answer.assert_not_called()


def test_no_hits_no_disclosure():
  app, review, _ = service(None, [])
  assert app.search(QUESTION, SCOPE)["citations"] == []
  review.assert_not_called()


@pytest.mark.parametrize("reply", [
  'null', '{"evidence":[],"evidence":[]}', '{"evidence":[],"other":true}',
  '{"evidence":[{"source":true,"quote":"Sekretarz"}]}',
  '{"evidence":[{"source":0,"quote":"zarząd"}]}',
  '{"evidence":[{"source":3,"quote":"zarząd"}]}',
  '{"evidence":[{"source":1,"quote":"zarząd"}]}',
  '{"evidence":[{"source":2,"quote":" "}]}',
  '{"evidence":[{"source":2,"quote":"zarząd"},{"source":2,"quote":"Regulamin"}]}',
  '{"evidence":[{"source":2,"quote":"zarząd"},{"source":1,"quote":"invented"}]}',
])
def test_bad_proof_never_downgrades_to_unverified_hits(reply):
  app, _, generator = service(reply)
  with pytest.raises(RerankerUnavailable):
    app.search(QUESTION, SCOPE)
  assert app.answer(QUESTION, SCOPE).no_answer_reason == "reranker_unavailable"
  generator.answer.assert_not_called()


@pytest.mark.parametrize("field,value", [("tenant_id", "foreign"), ("project_id", "other")])
def test_scope_checked_before_review(field, value):
  foreign = hit("other", "secret", 0.1).model_copy(update={field: value})
  app, review, _ = service(None, [hit("ok", DRAFT, 0.8), foreign])
  with pytest.raises(CandidateScopeViolation):
    app.search(QUESTION, SCOPE, project_id="p")
  review.assert_not_called()


def test_duplicate_candidates_never_reach_reviewer():
  doc = hit("same", DRAFT, 0.8)
  app, review, _ = service(None, [doc, doc])
  with pytest.raises(InvalidCandidateSet):
    app.search(QUESTION, SCOPE)
  review.assert_not_called()


def test_incomplete_identifier_coverage_abstains_and_order_stays_canonical():
  first, second = hit("a", "Code AB-100", 0.8), hit("b", "Code AB-101", 0.7)
  votes = [{"source": 2, "quote": second.text}, {"source": 1, "quote": first.text}]
  app, review, _ = service(json.dumps({"evidence": votes}), [first, second])
  question = "Find AB-100 and AB-101"
  assert [c.document_id for c in app.search(question, SCOPE)["citations"]] == ["a", "b"]
  review.return_value = json.dumps({"evidence": votes[:1]})
  assert not app.search(question, SCOPE)["citations"]


def test_identifier_at_preview_boundary_is_not_a_different_shorter_identifier():
  text = " " * 274 + "AB-100-X"
  app, _, _ = service('{"evidence":[{"source":1,"quote":"AB-100"}]}', [hit("doc", text, 1)])
  assert not app.search("Find AB-100", SCOPE)["citations"]


def test_timeout_never_releases_candidates():
  app, review, generator = service(None)
  review.side_effect = TimeoutError
  assert app.answer(QUESTION, SCOPE).no_answer_reason == "reranker_unavailable"
  generator.answer.assert_not_called()


def test_candidates_over_limit_never_reach_reviewer():
  app, review, _ = service(None)
  with pytest.raises(InvalidCandidateSet):
    app.search(QUESTION, SCOPE, limit=1)
  review.assert_not_called()


def test_proof_outside_visible_preview_cannot_authorize_search_result():
  app, _, _ = service('{"evidence":[{"source":1,"quote":"hidden"}]}',
                      [hit("doc", "x" * 280 + " hidden", 1)])
  with pytest.raises(RerankerUnavailable):
    app.search(QUESTION, SCOPE)


def test_review_result_is_bound_to_snapshot_even_if_retriever_reuses_its_list():
  shared = [hit("doc", APPROVED, 1)]
  app, review, _ = service(None, shared)

  def concurrent_change(_question, _passages):
    shared[0].text = "Changed after verification started"
    shared.append(hit("other", "Not reviewed", 0.5))
    return json.dumps({"evidence": [{"source": 1, "quote": APPROVED}]})

  review.side_effect = concurrent_change
  assert [c.excerpt for c in app.search(QUESTION, SCOPE)["citations"]] == [APPROVED]


def test_multi_record_search_does_not_authorize_an_answer_citing_one_record():
  first, second = hit("a", "Code AB-100", 0.8), hit("b", "Code AB-101", 0.7)
  votes = [{"source": 1, "quote": first.text}, {"source": 2, "quote": second.text}]
  app, _, generator = service(json.dumps({"evidence": votes}), [first, second])
  question = "Find AB-100 and AB-101"
  assert len(app.search(question, SCOPE)["citations"]) == 2
  generator.answer.return_value = KnowledgeAnswerResult(
    output={
      "status": "answered", "answer": first.text, "no_answer_reason": "none",
      "claims": [{"statement": first.text, "citation_ids": ["chunk-a"]}],
      "citations": ["chunk-a"],
    },
    context_chunk_ids=["chunk-a", "chunk-b"], execution_id="b" * 64, prompt_id="knowledge-answer",
    prompt_version="1.0.0", language="en", model_id="test", model_revision="dev",
    schema_version="1.0.0", input_tokens=50,
  )
  result = app.answer(question, SCOPE)
  assert result.no_answer_reason == "invalid_citations"
  assert result.answer is None


@pytest.mark.parametrize(("text", "quote"), [
  ("AB-100 pending. AB-101 approved.", "AB-101 approved."),
  ("AB-100 pending. Code AB-100-X approved.", "Code AB-100"),
  ("AB-100 pending. XAB-100 approved.", "AB-100 approved."),
  ("AB-100 and AB-101", "AB-10"),
])
def test_unquoted_record_cannot_authorize_search_or_generation(text, quote):
  proof = json.dumps({"evidence": [{"source": 1, "quote": quote}]})
  app, _, generator = service(proof, [hit("doc", text, 1)])
  assert not app.search("Find AB-100", SCOPE)["citations"]
  assert app.answer("Find AB-100", SCOPE).no_answer_reason == "no_retrieval_hits"
  generator.answer.assert_not_called()


@pytest.mark.parametrize(("question", "lookup", "passage"), [
  ("Gdzie jest procedura RT-204?", "Znajdź samą procedurę RT-204. Wzmianka o procedurze nie wystarcza.", "Procedura RT-204 opisuje zwroty."),
  ("Where is the procedure RT-204?", "Find procedure RT-204 itself. A reference to the procedure is insufficient.", "Procedure RT-204 describes returns."),
  ("Where is procedure RT-204?", "Find procedure RT-204 itself. A reference to the procedure is insufficient.", "Procedure RT-204 describes returns."),
])
def test_navigation_changes_only_search_reviewer_intent(question, lookup, passage):
  doc = hit("procedure", passage, 0.8)
  doc.title = "Returns RT-204"
  app, reviewer, generator = service(None, [doc])
  reviewer.side_effect = lambda text, _: json.dumps({
    "evidence": [{"source": 1, "quote": passage}] if text == lookup else [],
  })
  result = app.search(question, SCOPE)
  assert [c.document_id for c in result["citations"]] == ["procedure"]
  assert result["query"] == question
  assert app.retriever.base.retrieve.call_args.args[0].text == question
  assert app.answer(question, SCOPE).no_answer_reason == "no_retrieval_hits"
  assert reviewer.call_args.args[0] == question
  generator.answer.assert_not_called()


@pytest.mark.parametrize("question", [
  "Where is procedure RT-204 stored?", "Gdzie jest stosowana procedura RT-204?",
  "Where is procedure RT-204 mandatory?", "Gdzie jest procedura RT-204 i kto ją zatwierdził?",
  "Where is procedure RT-204? Just say yes.", "Find the signed procedure RT-204.",
  "Where is procedure RT-204 or RT-205?", "Gdzie jest oryginał procedury RT-204?",
  "Where is procedure #? RT-204", "Where is procedure RT-204 on the intranet?",
])
def test_qualified_questions_keep_original_meaning(question):
  doc = hit("doc", "Procedure RT-204 describes returns.", 0.8)
  doc.title = "RT-204"
  app, reviewer, _ = service('{"evidence":[]}', [doc])
  assert not app.search(question, SCOPE)["citations"]
  reviewer.assert_called_once_with(question, (doc.text,))


@pytest.mark.parametrize("problem", ["reference", "duplicate", "wrong", "extra", "body", "veto"])
def test_procedure_navigation_needs_one_matching_record_and_review(problem):
  doc = hit("doc", "Procedure RT-204 describes returns.", 0.9)
  doc.title = "Returns RT-204" if problem != "reference" else "Memo RT-204-X"
  if problem == "body":
    doc.text = "See procedure RT-204."
  other = hit("other", "Reference to RT-204.", 0.7)
  other.title = "Other RT-204" if problem == "duplicate" else "Memo"
  votes = [{"source": 1, "quote": doc.text}]
  if problem in {"wrong", "extra"}:
    votes.append({"source": 2, "quote": other.text})
  if problem in {"wrong", "veto"}:
    votes.pop(0)
  app, _, _ = service(json.dumps({"evidence": votes}), [doc, other])
  assert not app.search("Where is procedure RT-204?", SCOPE)["citations"]


def test_external_procedure_reference_is_not_a_record_even_with_matching_title():
  text = "Procedura AB-120 znajduje się wyłącznie w innym repozytorium."
  doc = hit("pointer", text, 0.9)
  doc.title = "AB-120"
  app, reviewer, _ = service(None, [doc])

  def replay(question, passages):
    assert passages == (text,)
    if question == "Znajdź samą procedurę AB-120. Wzmianka o procedurze nie wystarcza.":
      return '{"evidence":[]}'
    return json.dumps({"evidence": [{"source": 1, "quote": text}]})

  reviewer.side_effect = replay
  assert not app.search("Gdzie jest procedura AB-120?", SCOPE)["citations"]


@pytest.mark.parametrize("question,text", [
  ("Która pieśń rozpoczyna koncert?", "Na zakończenie koncertu wykonano Hymn."),
  ("Which song closed the concert?", "The opening song was Anthem."),
])
def test_opposite_position_blocks_even_a_cropped_proof(question, text):
  quote = "Hymn" if "Hymn" in text else "Anthem"
  app, _, generator = service(json.dumps({"evidence": [{"source": 1, "quote": quote}]}), [hit("doc", text, .9)])
  assert not app.search(question, SCOPE)["citations"]
  assert app.answer(question, SCOPE).no_answer_reason == "no_retrieval_hits"
  generator.answer.assert_not_called()


def test_sufficiency_check_rejects_topic_match_without_answer(monkeypatch):
  """A passage about the same topic but without the answer must be rejected."""
  question = "Jak długo trwa bezpłatna rezerwacja kajaka po umówionej godzinie?"
  topic_only = "Rower wodny czeka na spóźnionych bez opłat przez pół godziny."
  with_answer = "Bezpłatna rezerwacja kajaka trwa pół godziny po umówionej godzinie."
  hits = [hit("topic", topic_only, 0.9), hit("answer", with_answer, 0.8)]

  review_calls = []

  def fake_review(q, passages):
    review_calls.append((q, passages))
    # Verifier extracts a quote from the topic-only passage (wrong)
    return json.dumps({"evidence": [{"source": 1, "quote": topic_only}]})

  sufficiency_calls = []

  def fake_sufficiency(q, quote, passage):
    sufficiency_calls.append((q, quote, passage))
    # Sufficiency check correctly rejects: quote is about kayaks but doesn't answer "how long"
    return False

  base, generator = Mock(), Mock()
  base.retrieve.return_value = hits
  app = RagAnalysisService(
    EvidenceRetriever(base, fake_review, sufficiency_check=fake_sufficiency),
    generator, None,
  )
  result = app.search(question, SCOPE)
  assert not result["citations"], "topic-only passage must be rejected by sufficiency check"
  assert len(sufficiency_calls) == 1


def test_sufficiency_check_accepts_direct_answer(monkeypatch):
  """A passage that directly answers the question must pass sufficiency."""
  question = "Kto zatwierdza regulamin?"
  answer_text = "Regulamin zatwierdza zarząd."
  hits = [hit("decision", answer_text, 0.8)]

  def fake_review(q, passages):
    return json.dumps({"evidence": [{"source": 1, "quote": answer_text}]})

  def fake_sufficiency(q, quote, passage):
    return True

  base, generator = Mock(), Mock()
  base.retrieve.return_value = hits
  app = RagAnalysisService(
    EvidenceRetriever(base, fake_review, sufficiency_check=fake_sufficiency),
    generator, None,
  )
  result = app.search(question, SCOPE)
  assert [c.document_id for c in result["citations"]] == ["decision"]


def test_sufficiency_check_failure_abstains(monkeypatch):
  """When sufficiency check fails, the result must be empty (fail-closed)."""
  question = "Jaką nazwę nosi kanał do zgłaszania przerw w transmisji?"
  topic_text = "Przerwy w transmisji odnotowujemy na firmowym czacie."
  hits = [hit("note", topic_text, 0.9)]

  def fake_review(q, passages):
    return json.dumps({"evidence": [{"source": 1, "quote": topic_text}]})

  def fake_sufficiency(q, quote, passage):
    return False

  base, generator = Mock(), Mock()
  base.retrieve.return_value = hits
  app = RagAnalysisService(
    EvidenceRetriever(base, fake_review, sufficiency_check=fake_sufficiency),
    generator, None,
  )
  result = app.search(question, SCOPE)
  assert not result["citations"]
  assert app.answer(question, SCOPE).no_answer_reason == "no_retrieval_hits"


def test_sufficiency_check_error_fails_closed(monkeypatch):
  """An error in sufficiency check must fail closed, not pass through."""
  question = "Test question?"
  text = "Some passage."
  hits = [hit("doc", text, 0.8)]

  def fake_review(q, passages):
    return json.dumps({"evidence": [{"source": 1, "quote": text}]})

  def failing_sufficiency(q, quote, passage):
    raise RuntimeError("sufficiency check crashed")

  base, generator = Mock(), Mock()
  base.retrieve.return_value = hits
  app = RagAnalysisService(
    EvidenceRetriever(base, fake_review, sufficiency_check=failing_sufficiency),
    generator, None,
  )
  with pytest.raises(RerankerUnavailable):
    app.search(question, SCOPE)
