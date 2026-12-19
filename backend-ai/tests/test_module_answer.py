from unittest.mock import Mock

import pytest

from app.generation.models import KnowledgeAnswerResult
from app.rag.application import RagAnalysisService
from app.rag.models import AccessScope, RetrievalHit

SCOPE = AccessScope(tenant_id="t", user_id="u", project_ids=["p"])
FACT = "Never deploy JOB-42 unless the owner approves."


def passage(code, text):
  return RetrievalHit(module_id=code, document_id="doc", chunk_id="original", tenant_id="t",
                      project_id="p", source_uri="knowledge://doc", content_version="v2",
                      embedding_version="e", text=text, score=0.9, title="Deployment")


def choose(request):
  hit = next(h for h in request.context if h.text == FACT)
  return KnowledgeAnswerResult(
    output={"status": "answered", "answer": FACT, "no_answer_reason": "none",
            "claims": [{"statement": FACT, "citation_ids": [hit.chunk_id]}],
            "citations": [hit.chunk_id]},
    context_chunk_ids=[hit.chunk_id], execution_id="a" * 64, prompt_id="knowledge-answer",
    prompt_version="3.0.0", language="en", model_id="test", model_revision="dev",
    schema_version="1.0.0", input_tokens=50)


@pytest.mark.parametrize("prefix", ["[OPS-01] ", ""])
def test_scoped_answer_preserves_factual_id_and_cites_original(prefix):
  base, generator = Mock(), Mock(knowledge_prompt_version="3.0.0")
  generator.answer.side_effect = choose
  base.retrieve.return_value = [passage("OPS-01", "Introduction. " * 90 + FACT)]
  question = "When can I deploy JOB-42?"
  result = RagAnalysisService(base, generator, None).answer(
    prefix + question, SCOPE, **({} if prefix else {"module_id": "OPS-01"}))
  query = base.retrieve.call_args.args[0]
  assert (query.module_id, query.text) == ("OPS-01", question)
  assert generator.answer.call_args.args[0].task == question
  assert result.answer == FACT
  assert result.claims[0].citation_ids == ["original"]
  assert [(c.chunk_id, c.excerpt, c.content_version) for c in result.citations] == [("original", FACT, "v2")]


@pytest.mark.parametrize("code,text", [(None, FACT), ("OPS-02", FACT), ("OPS-01", "x" * 1200 + ".")])
def test_no_fallback_to_unbound_wrong_or_truncated_source(code, text):
  base, generator = Mock(), Mock(knowledge_prompt_version="3.0.0")
  base.retrieve.return_value = [passage(code, text)]
  result = RagAnalysisService(base, generator, None).answer("[OPS-01] When can I deploy JOB-42?", SCOPE)
  assert result.answer is None
  generator.answer.assert_not_called()


def test_inline_code_has_same_lexical_identity_as_question():
  from app.rag.hybrid import HybridRetrievalCore
  tokens = HybridRetrievalCore._tokens
  assert set(tokens("PromptRegistry")) <= set(tokens("See `PromptRegistry`."))


def test_answer_contract_has_separate_module():
  from app.http.schemas import KnowledgeAnswerApiRequest
  assert KnowledgeAnswerApiRequest(query="Who?", module_id="OPS-01").module_id == "OPS-01"


def test_repeated_scope_or_conflict_cannot_expand_access():
  base = Mock()
  service = RagAnalysisService(base, Mock(), None)
  for query in ("[OPS-02] Who?", "[OPS-01] [OPS-02] Who?"):
    assert service.answer(query, SCOPE, module_id="OPS-01").answer is None
  base.retrieve.assert_not_called()


def test_never_omit_exception_to_fit_preview():
  base, generator = Mock(), Mock(knowledge_prompt_version="3.0.0")
  base.retrieve.return_value = [passage("OPS-01", "Deployment allowed. Except when " + "x" * 280 + ".")]
  assert RagAnalysisService(base, generator, None).answer("[OPS-01] May we deploy?", SCOPE).answer is None
  generator.answer.assert_not_called()


def test_unqualified_long_gufo_evidence_has_same_parent_after_reversal():
  from app.rag.module_evidence import ModuleRetriever
  from app.rag.models import RetrievalQuery
  base = Mock()
  first = passage("OPS-01", "Introduction. " * 90 + FACT)
  second = first.model_copy(update={"chunk_id": "other", "text": FACT + " More details." * 60})
  query = RetrievalQuery(scope=SCOPE, text="When can I deploy JOB-42?")
  parents = []
  for order in ([first, second], [second, first]):
    base.retrieve.return_value = order
    hits = ModuleRetriever(base).retrieve(query)
    matches = [h.parent_chunk_id for h in hits if h.text == FACT]
    assert len(matches) == 1
    parents.extend(matches)
  assert parents[0] == parents[1]


def test_excerpt_budget_never_expands_parent_retrieval_limit():
  from app.rag.hybrid import InvalidCandidateSet
  base = Mock()
  first = passage("OPS-01", "Introduction. " * 90 + FACT)
  base.retrieve.return_value = [first, first.model_copy(update={"chunk_id": "extra"})]
  with pytest.raises(InvalidCandidateSet):
    RagAnalysisService(base, Mock(), None).answer("[OPS-01] Who?", SCOPE, limit=1)


def test_conflict_review_receives_entire_parent_once_even_when_excerpt_selected():
  import json
  base, generator, reviewer = Mock(), Mock(knowledge_prompt_version="3.0.0"), Mock()
  text = "Introduction. " * 90 + FACT + " The policy was revoked."
  base.retrieve.return_value = [passage("OPS-01", text)]
  generator.answer.side_effect = choose
  reviewer.review.side_effect = lambda _, texts: json.dumps({
    "evidence": [{"source": texts.index(FACT) + 1, "quote": FACT}]})
  reviewer.sufficiency_check.return_value = True
  reviewer.supports.return_value = False
  question = "When can I deploy JOB-42?"
  result = RagAnalysisService(base, generator, None, knowledge_reviewer=reviewer).answer(
    question, SCOPE, module_id="OPS-01")
  assert result.answer is None
  reviewer.supports.assert_called_once_with(question, FACT, FACT, (text,))


@pytest.mark.parametrize("count", [5, 18, 19, 20, 25])
def test_crowded_evidence_keeps_shared_and_technical_sources_in_both_orders(count):
  from app.rag.module_evidence import ModuleRetriever
  from app.rag.models import RetrievalQuery
  base = Mock()
  shared = passage(None, "The migration lead approves a rollback. " + "Other context. " * 28)
  crowded = passage("OPS-01", " ".join(
    f"Who approves a Nimbus migration rollback is not addressed in checklist {i}." for i in range(count)
  )).model_copy(update={"document_id": "technical", "chunk_id": "technical", "title": "Nimbus"})
  query = RetrievalQuery(scope=SCOPE, text="Who approves a Nimbus migration rollback?")
  orders = []
  for hits in ([shared, crowded], [crowded, shared]):
    base.retrieve.return_value = hits
    retriever = ModuleRetriever(base, prefer_titles=True)
    selected = retriever.retrieve(query)
    assert len(selected) == min(count + 2, 20)
    if count < 20:
      # Already represented, even if the shared proof is the very last item.
      assert [h.document_id for h in selected] == ["technical"] * count + ["doc"] * min(2, 20 - count)
    else:
      assert {h.document_id for h in selected[:2]} == {"technical", "doc"}
    assert any(h.text == "The migration lead approves a rollback." for h in selected)
    assert retriever.parents == {h.chunk_id: h.text for h in hits}
    orders.append([h.chunk_id for h in selected])
  assert orders[0] == orders[1]


def test_numbered_steps_never_append_next_step_number_to_a_citation():
  from app.rag.module_evidence import ModuleRetriever
  from app.rag.models import RetrievalQuery
  base = Mock()
  text = "Introduction. " * 24 + "\n\n7. Keep the prior collection.\n8. Switch back on failure."
  base.retrieve.return_value = [passage(None, text)]
  selected = ModuleRetriever(base).retrieve(RetrievalQuery(scope=SCOPE, text="Which collection?"))
  assert "Keep the prior collection." in [h.text for h in selected]
  assert "Switch back on failure." in [h.text for h in selected]


def test_twenty_distinct_sources_fit_in_both_orders():
  from app.rag.module_evidence import ModuleRetriever
  from app.rag.models import RetrievalQuery
  base = Mock()
  query = RetrievalQuery(scope=SCOPE, text="Which records mention Nimbus?", limit=20)
  hits = [passage(None, f"Record {i} is current. " + "Other context. " * 22).model_copy(
    update={"document_id": f"doc-{i}", "chunk_id": f"parent-{i}"}) for i in range(20)]
  for order in (hits, hits[::-1]):
    base.retrieve.return_value = order
    selected = ModuleRetriever(base, prefer_titles=True).retrieve(query)
    assert len(selected) == 20
    assert {h.document_id for h in selected} == {h.document_id for h in hits}


def test_incomplete_numbered_list_cannot_supply_a_standalone_number_as_evidence():
  from app.rag.module_evidence import ModuleRetriever
  from app.rag.models import RetrievalQuery
  base = Mock()
  base.retrieve.return_value = [passage(None, "Introduction. " * 24 + "\n7. Keep this.\n8.")]
  hits = ModuleRetriever(base).retrieve(RetrievalQuery(scope=SCOPE, text="Which number?"))
  assert {h.text for h in hits} == {"Introduction.", "Keep this."}


@pytest.mark.parametrize("trim", [False, True])
@pytest.mark.parametrize("single", [False, True])
def test_reviewed_sources_cannot_be_reselected_or_silently_trimmed(trim, single):
  import json
  from dataclasses import dataclass
  from app.rag.adapters import OpenAICompatibleGenerationProvider

  @dataclass
  class Render:
    allowed_chunk_ids: tuple
    input_tokens: int = 4

  base, reviewer, generator = Mock(), Mock(), Mock(knowledge_prompt_version="3.0.0")
  first = passage(None, "Keep the old index.")
  second = first.model_copy(update={"chunk_id": "other", "document_id": "backup",
                                    "text": "Keep the backup read-only."})
  reviewer.review.side_effect = lambda _, texts: json.dumps({"evidence": [
    {"source": i, "quote": t} for i, t in enumerate(texts, 1)]})
  reviewer.sufficiency_check.return_value = True
  reviewer.supports.return_value = True
  provider = OpenAICompatibleGenerationProvider(
    base_url="http://127.0.0.1:18335", api_key="test", prompt_registry=Mock(),
    prompt_renderer=Mock(), prompt_id="knowledge-answer", prompt_version="3.0.0", client=Mock())
  provider._select_facts = Mock(side_effect=AssertionError("second selection can discard a proof"))

  def answer(req):
    ids = tuple(h.chunk_id for h in req.context)
    provider.prompt_renderer.render.return_value = Render(ids[:-1] if trim else ids)
    output, rendered = provider._extract_records(req, None)
    return KnowledgeAnswerResult(
      output=output, context_chunk_ids=list(rendered.allowed_chunk_ids), execution_id="a"*64,
      prompt_id="knowledge-answer", prompt_version="3.0.0", language="en", model_id="test",
      model_revision="dev", schema_version="1.0.0", input_tokens=rendered.input_tokens)

  generator.answer.side_effect = answer
  service = RagAnalysisService(base, generator, None, prefer_evidence_titles=True,
                               knowledge_reviewer=reviewer, assemble_single_reviewed=single)
  results = []
  inputs = [first] if single else [first, second]
  for order in (inputs, inputs[::-1]):
    base.retrieve.return_value = order
    result = service.answer("What should we keep?", SCOPE)
    if trim:
      assert not result.answer and not result.citations
      reviewer.supports.assert_not_called()
    else:
      assert set(result.answer.splitlines()) == {item.text for item in inputs}
      assert {c.chunk_id for c in result.citations} == {item.chunk_id for item in inputs}
      assert result.generation.input_tokens == 0
      reviewer.supports.assert_called()
      results.append((result.answer, [c.chunk_id for c in result.citations]))
  if not trim:
    assert results[0] == results[1]
    reviewer.supports.return_value = False
    rejected = service.answer("What should we keep?", SCOPE)
    assert rejected.no_answer_reason == "insufficient_context" and not rejected.citations


@pytest.mark.parametrize("enabled,sufficient,supported", [
  (False, True, True), (True, True, True), (True, False, True), (True, True, False),
])
def test_local_single_requires_both_reviews(enabled, sufficient, supported):
  from app.rag.models import ReviewedAnswerRequest
  base, reviewer, generator = Mock(), Mock(), Mock(knowledge_prompt_version="3.0.0")
  base.retrieve.return_value = [passage(None, FACT)]
  reviewer.review.return_value = '{"evidence":[{"source":1,"quote":"Never deploy JOB-42 unless the owner approves."}]}'
  reviewer.sufficiency_check.return_value = sufficient
  reviewer.supports.return_value = supported
  generator.answer.side_effect = choose
  svc = RagAnalysisService(base, generator, None, prefer_evidence_titles=True,
                           knowledge_reviewer=reviewer, assemble_single_reviewed=enabled)
  result = svc.answer("When can I deploy JOB-42?", SCOPE)
  assert bool(result.answer) == (sufficient and supported)
  if not sufficient:
    generator.answer.assert_not_called()
  else:
    assert isinstance(generator.answer.call_args.args[0], ReviewedAnswerRequest) == enabled
    reviewer.supports.assert_called_once()
  if not result.answer:
    assert not result.citations
