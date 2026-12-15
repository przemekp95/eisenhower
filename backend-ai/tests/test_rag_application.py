import pytest

from app.generation.models import (
  ClassificationOutput,
  GenerationResult,
  KnowledgeAnswerClaim,
  KnowledgeAnswerOutput,
  KnowledgeAnswerResult,
)
from app.rag.application import RagAnalysisService
from app.rag.errors import GenerationProviderUnavailable, InvalidGenerationOutput
from app.rag.hybrid import RerankerUnavailable
from app.rag.models import AccessScope, RetrievalHit


class StubRetriever:
  def __init__(self, hits):
    self.hits = hits
    self.queries = []

  def retrieve(self, query):
    self.queries.append(query)
    return self.hits


class UnavailableRerankerRetriever:
  def retrieve(self, _query):
    raise RerankerUnavailable("reranker provider failed")


class StubGenerator:
  def __init__(self, result=None, error=None):
    self.result = result
    self.error = error
    self.requests = []

  def generate(self, request):
    self.requests.append(request)
    if self.error:
      raise self.error
    return self.result

  def answer(self, request):
    self.requests.append(request)
    if self.error:
      raise self.error
    return self.result


class StubFallback:
  def classify_task(self, _task, **_kwargs):
    return {"quadrant": 1, "quadrant_name": "Delegate", "confidence": 0.61}


def generation_result(output):
  return GenerationResult(
    output=output,
    execution_id="a" * 64,
    prompt_id="eisenhower-classifier",
    prompt_version="1.0.0",
    language="en",
    model_id="org/model",
    model_revision="model-revision",
    schema_version="1.0.0",
    input_tokens=100,
    context_chunk_ids=["chunk-1"],
  )


def knowledge_result(output):
  return KnowledgeAnswerResult(
    output=output,
    execution_id="b" * 64,
    prompt_id="knowledge-answer",
    prompt_version="1.0.0",
    language="pl",
    model_id="org/model",
    model_revision="model-revision",
    schema_version="1.0.0",
    input_tokens=120,
    context_chunk_ids=["chunk-1"],
  )


def classified_output(*, quadrant, urgent, important, citations):
  return ClassificationOutput(
    status="classified",
    urgent=urgent,
    important=important,
    quadrant=quadrant,
    facts=[],
    evidence=[],
    citations=citations,
    explanation="Grounded classification.",
    confidence=0.82,
    no_answer_reason=None,
  )


def test_rag_analysis_returns_only_acl_scoped_citations():
  hits = [
    RetrievalHit(
      chunk_id="chunk-1",
      document_id="doc-1",
      text="The roadmap is important but has no immediate deadline.",
      score=0.88,
      source_uri="task://roadmap",
      title="Roadmap",
      tenant_id="tenant-a",
      project_id="project-1",
      embedding_version="minilm-v1",
      content_version="v1",
    )
  ]
  generator = StubGenerator(
    generation_result(
      classified_output(quadrant=2, urgent=False, important=True, citations=["chunk-1"])
    )
  )
  service = RagAnalysisService(StubRetriever(hits), generator, StubFallback())

  result = service.analyze(
    "Prepare strategic roadmap",
    AccessScope(tenant_id="tenant-a", user_id="user-1", project_ids=["project-1"]),
  )

  assert result.mode == "rag"
  assert result.quadrant == 2
  assert result.citations[0].chunk_id == "chunk-1"
  assert result.citations[0].source_uri == "task://roadmap"
  assert result.model_dump()["retrieval"]["hit_count"] == 1
  assert result.generation.execution_id == "a" * 64
  assert generator.requests[0].language == "en"


def test_rag_analysis_falls_back_without_citations_when_default_reranker_is_unavailable():
  service = RagAnalysisService(UnavailableRerankerRetriever(), None, StubFallback())

  result = service.analyze(
    "Prepare roadmap",
    AccessScope(tenant_id="tenant-a", user_id="user-1", project_ids=["project-1"]),
  )

  assert result.mode == "fallback"
  assert result.fallback_reason == "reranker_unavailable"
  assert result.citations == []
  assert result.retrieval.hit_count == 0


def test_rag_analysis_rejects_generator_citations_not_present_in_context():
  hit = RetrievalHit(
    chunk_id="allowed",
    document_id="doc-1",
    text="Known context",
    score=0.8,
    source_uri="knowledge://1",
    title="Known",
    tenant_id="tenant-a",
    embedding_version="minilm-v1",
    content_version="v1",
  )
  generator = StubGenerator(
    generation_result(
      classified_output(quadrant=0, urgent=True, important=True, citations=["invented"])
    )
  )
  service = RagAnalysisService(StubRetriever([hit]), generator, StubFallback())

  result = service.analyze("Task", AccessScope(tenant_id="tenant-a", user_id="user-1"))

  assert result.mode == "fallback"
  assert result.fallback_reason == "invalid_citations"
  assert result.citations == []


def test_rag_analysis_returns_no_answer_for_valid_insufficient_evidence():
  hit = RetrievalHit(
    chunk_id="chunk-1",
    document_id="doc-1",
    text="Context without urgency or importance evidence.",
    score=0.8,
    source_uri="knowledge://1",
    title="Known",
    tenant_id="tenant-a",
    embedding_version="minilm-v1",
    content_version="v1",
  )
  output = ClassificationOutput(
    status="insufficient_evidence",
    urgent=None,
    important=None,
    quadrant=None,
    facts=[],
    evidence=[],
    citations=[],
    explanation="Missing evidence for both axes.",
    confidence=None,
    no_answer_reason="missing_urgency_and_importance",
  )
  service = RagAnalysisService(
    StubRetriever([hit]),
    StubGenerator(generation_result(output)),
    StubFallback(),
  )

  result = service.analyze(
    "Ambiguous task",
    AccessScope(tenant_id="tenant-a", user_id="user-1"),
    language="pl",
  )

  assert result.mode == "no_answer"
  assert result.quadrant is None
  assert result.fallback_reason == "missing_urgency_and_importance"


def test_rag_analysis_falls_back_when_retrieval_has_no_grounding():
  service = RagAnalysisService(StubRetriever([]), StubGenerator(), StubFallback())

  result = service.analyze("Task", AccessScope(tenant_id="tenant-a", user_id="user-1"))

  assert result.mode == "fallback"
  assert result.quadrant == 1
  assert result.fallback_reason == "no_retrieval_hits"


def test_rag_analysis_falls_back_when_generation_provider_is_unavailable():
  hit = RetrievalHit(
    chunk_id="chunk-1",
    document_id="doc-1",
    text="Known context",
    score=0.8,
    source_uri="knowledge://1",
    title="Known",
    tenant_id="tenant-a",
    embedding_version="minilm-v1",
    content_version="v1",
  )
  service = RagAnalysisService(
    StubRetriever([hit]),
    StubGenerator(error=GenerationProviderUnavailable("vLLM timeout")),
    StubFallback(),
  )

  result = service.analyze("Task", AccessScope(tenant_id="tenant-a", user_id="user-1"))

  assert result.mode == "fallback"
  assert result.fallback_reason == "generation_unavailable"


@pytest.mark.parametrize(
  "reason",
  [
    "generation_timeout",
    "generation_connection_error",
    "generation_rate_limited",
    "generation_server_error",
    "generation_circuit_open",
    "invalid_generation_output",
  ],
)
def test_rag_analysis_preserves_bounded_generation_failure_reason(reason):
  hit = RetrievalHit(
    chunk_id="chunk-1",
    document_id="doc-1",
    text="Known context",
    score=0.8,
    source_uri="knowledge://1",
    title="Known",
    tenant_id="tenant-a",
    embedding_version="minilm-v1",
    content_version="v1",
  )
  error_type = InvalidGenerationOutput if reason == "invalid_generation_output" else GenerationProviderUnavailable
  service = RagAnalysisService(
    StubRetriever([hit]),
    StubGenerator(error=error_type("provider failure", reason=reason)),
    StubFallback(),
  )

  result = service.analyze("Task", AccessScope(tenant_id="tenant-a", user_id="user-1"))

  assert result.mode == "fallback"
  assert result.fallback_reason == reason


def test_retrieval_only_analysis_collects_summary_without_calling_generation():
  hit = RetrievalHit(
    chunk_id="chunk-1",
    document_id="doc-1",
    text="Known context",
    score=0.8,
    source_uri="knowledge://1",
    title="Known",
    tenant_id="tenant-a",
    embedding_version="minilm-v1",
    content_version="v1",
  )
  service = RagAnalysisService(StubRetriever([hit]), None, StubFallback())

  result = service.analyze("Task", AccessScope(tenant_id="tenant-a", user_id="user-1"))

  assert service.generation_enabled is False
  assert result.mode == "fallback"
  assert result.fallback_reason == "generation_disabled"
  assert result.retrieval.hit_count == 1


def test_rag_analysis_falls_back_when_generation_output_is_invalid():
  hit = RetrievalHit(
    chunk_id="chunk-1",
    document_id="doc-1",
    text="Known context",
    score=0.8,
    source_uri="knowledge://1",
    title="Known",
    tenant_id="tenant-a",
    embedding_version="minilm-v1",
    content_version="v1",
  )
  service = RagAnalysisService(
    StubRetriever([hit]),
    StubGenerator(error=InvalidGenerationOutput("malformed schema")),
    StubFallback(),
  )

  result = service.analyze("Task", AccessScope(tenant_id="tenant-a", user_id="user-1"))

  assert result.mode == "fallback"
  assert result.fallback_reason == "invalid_generation_output"


def test_rag_analysis_does_not_hide_unexpected_programming_errors():
  hit = RetrievalHit(
    chunk_id="chunk-1",
    document_id="doc-1",
    text="Known context",
    score=0.8,
    source_uri="knowledge://1",
    title="Known",
    tenant_id="tenant-a",
    embedding_version="minilm-v1",
    content_version="v1",
  )
  service = RagAnalysisService(
    StubRetriever([hit]),
    StubGenerator(error=ValueError("programming error")),
    StubFallback(),
  )

  with pytest.raises(ValueError, match="programming error"):
    service.analyze("Task", AccessScope(tenant_id="tenant-a", user_id="user-1"))


def test_knowledge_search_returns_retrieval_citations_without_generation():
  hit = RetrievalHit(
    chunk_id="chunk-1",
    document_id="doc-1",
    text="Known project context",
    score=0.8,
    source_uri="knowledge://1",
    title="Known",
    tenant_id="tenant-a",
    project_id="project-1",
    embedding_version="minilm-v1",
    content_version="v1",
  )
  retriever = StubRetriever([hit])
  service = RagAnalysisService(retriever, StubGenerator(), StubFallback())

  result = service.search(
    "project context",
    AccessScope(tenant_id="tenant-a", user_id="user-1", project_ids=["project-1"]),
    limit=5,
  )

  assert result["citations"][0].chunk_id == "chunk-1"
  assert result["answer"] is None
  assert retriever.queries[0].limit == 5


def test_knowledge_answer_returns_claim_level_grounded_answer():
  hit = RetrievalHit(
    chunk_id="chunk-1",
    document_id="doc-1",
    text="Qdrant is a rebuildable projection; MongoDB is canonical.",
    score=0.91,
    source_uri="knowledge://architecture",
    title="Architecture",
    tenant_id="tenant-a",
    project_id="project-1",
    embedding_version="bge-m3-v1",
    content_version="v1",
  )
  generator = StubGenerator(knowledge_result(KnowledgeAnswerOutput(
    status="answered",
    answer="MongoDB is canonical, while Qdrant can be rebuilt.",
    claims=[KnowledgeAnswerClaim(
      statement="MongoDB is canonical, while Qdrant is rebuildable.",
      citation_ids=["chunk-1"],
    )],
    citations=["chunk-1"],
    no_answer_reason="none",
  )))
  service = RagAnalysisService(StubRetriever([hit]), generator, StubFallback())

  result = service.answer(
    "Który magazyn jest kanoniczny?",
    AccessScope(tenant_id="tenant-a", user_id="user-1", project_ids=["project-1"]),
    language="pl",
  )

  assert result.status == "answered"
  assert result.answer == "MongoDB is canonical, while Qdrant can be rebuilt."
  assert result.claims[0].citation_ids == ["chunk-1"]
  assert result.citations[0].chunk_id == "chunk-1"
  assert result.generation.execution_id == "b" * 64


def test_knowledge_answer_abstains_without_calling_generator_when_retrieval_is_empty():
  generator = StubGenerator()
  service = RagAnalysisService(StubRetriever([]), generator, StubFallback())

  result = service.answer(
    "Podaj prywatny numer telefonu klienta",
    AccessScope(tenant_id="tenant-a", user_id="user-1"),
    language="pl",
  )

  assert result.status == "insufficient_evidence"
  assert result.answer is None
  assert result.citations == []
  assert result.no_answer_reason == "no_retrieval_hits"
  assert generator.requests == []


def test_knowledge_answer_rejects_foreign_or_uncited_generated_claims():
  hit = RetrievalHit(
    chunk_id="chunk-1",
    document_id="doc-1",
    text="Known context",
    score=0.9,
    source_uri="knowledge://1",
    title="Known",
    tenant_id="tenant-a",
    embedding_version="bge-m3-v1",
    content_version="v1",
  )
  output = KnowledgeAnswerOutput.model_construct(
    status="answered",
    answer="Unsupported answer",
    claims=[KnowledgeAnswerClaim.model_construct(
      statement="Unsupported claim",
      citation_ids=["invented"],
    )],
    citations=["invented"],
    no_answer_reason="none",
  )
  service = RagAnalysisService(
    StubRetriever([hit]), StubGenerator(knowledge_result(output)), StubFallback()
  )

  result = service.answer(
    "Question",
    AccessScope(tenant_id="tenant-a", user_id="user-1"),
  )

  assert result.status == "insufficient_evidence"
  assert result.answer is None
  assert result.citations == []
  assert result.no_answer_reason == "invalid_citations"


def test_knowledge_answer_fails_closed_when_provider_is_unavailable():
  hit = RetrievalHit(
    chunk_id="chunk-1",
    document_id="doc-1",
    text="Known context",
    score=0.9,
    source_uri="knowledge://1",
    title="Known",
    tenant_id="tenant-a",
    embedding_version="bge-m3-v1",
    content_version="v1",
  )
  service = RagAnalysisService(
    StubRetriever([hit]),
    StubGenerator(error=GenerationProviderUnavailable(
      "offline", reason="generation_connection_error"
    )),
    StubFallback(),
  )

  result = service.answer(
    "Question",
    AccessScope(tenant_id="tenant-a", user_id="user-1"),
  )

  assert result.status == "insufficient_evidence"
  assert result.no_answer_reason == "generation_connection_error"
  assert result.citations == []


def _answer_with_source(text, answer, *, query="Which room?", rendered=("chunk-1",)):
  hit = RetrievalHit(
    chunk_id="chunk-1", document_id="doc-1", text=text, score=0.9,
    source_uri="knowledge://rooms", title="Rooms", tenant_id="tenant-a",
    project_id="project-1", embedding_version="bge-m3-v1", content_version="v2",
  )
  output = KnowledgeAnswerOutput(
    status="answered", answer=answer, citations=["chunk-1"], no_answer_reason="none",
    claims=[KnowledgeAnswerClaim(statement=answer, citation_ids=["chunk-1"])],
  )
  generated = knowledge_result(output).model_copy(update={"context_chunk_ids": list(rendered)})
  service = RagAnalysisService(StubRetriever([hit]), StubGenerator(generated), StubFallback())
  return service.answer(query, AccessScope(
    tenant_id="tenant-a", user_id="user-1", project_ids=["project-1"],
  ))


@pytest.mark.parametrize("rendered", [(), ("other-chunk",)])
def test_answer_rejects_retrieved_citation_missing_from_rendered_prompt(rendered):
  result = _answer_with_source("Room seven.", "Room seven.", rendered=rendered)
  assert result.status == "insufficient_evidence"
  assert result.no_answer_reason == "invalid_citations"
  assert result.answer is None and not result.claims and not result.citations


@pytest.mark.parametrize("answer", ["Sala Żółta", "North meeting room"])
def test_answer_excerpt_contains_late_literal_evidence_in_original_spelling(answer):
  text = "Introduction. " * 36 + answer + ". " + "Appendix. " * 40
  result = _answer_with_source(text, answer.lower())
  citation, = result.citations
  assert answer in citation.excerpt
  assert citation.excerpt in text and len(citation.excerpt) <= 280
  assert citation.content_version == "v2"


def test_coded_answer_cannot_cite_a_longer_code_or_a_hidden_distant_code():
  for text in ["OPS-120 room seven.", "OPS-12 " + "Notes. " * 60 + "room seven."]:
    result = _answer_with_source(text, "room seven", query="Which room for OPS-12?")
    assert result.status == "insufficient_evidence"
    assert result.no_answer_reason == "invalid_citations"
    assert result.answer is None and not result.claims and not result.citations


def test_coded_answer_anchors_to_the_matching_code_and_literal_together():
  text = "OPS-120 room seven. " + "Notes. " * 60 + "OPS-12 room seven."
  result = _answer_with_source(text, "room seven", query="Which room for OPS-12?")
  citation, = result.citations
  assert "OPS-12 room seven." in citation.excerpt
  assert len(citation.excerpt) <= 280


def test_literal_excerpt_keeps_qualifiers_before_the_answer():
  text = "Background. " * 40 + "Only after approval, use room seven."
  citation, = _answer_with_source(text, "room seven").citations
  assert "Only after approval, use room seven." in citation.excerpt
  assert citation.excerpt in text and len(citation.excerpt) <= 280


def test_short_literal_excerpt_keeps_the_whole_source():
  text = "After the break, meet in room seven."
  citation, = _answer_with_source(text, "room seven").citations
  assert citation.excerpt == text


def test_coded_paraphrase_keeps_all_codes_without_synthesizing_a_prefix():
  text = "Notes. " * 60 + "OPS-12 and OPS-13 use the east wing."
  citation, = _answer_with_source(
    text, "East side.", query="Where are OPS-12 and OPS-13?",
  ).citations
  assert "OPS-12 and OPS-13" in citation.excerpt
  assert citation.excerpt in text and len(citation.excerpt) <= 280


def test_literal_excerpt_uses_whole_number_not_prefix_of_another_value():
  text = "Room 125. " + "Notes. " * 60 + "Your room is 12."
  citation, = _answer_with_source(text, "12").citations
  assert "Your room is 12." in citation.excerpt


def test_reject_literal_answer_too_long_for_a_single_visible_excerpt():
  text = "Long evidence " * 24
  result = _answer_with_source(text, text.strip())
  assert result.status == "insufficient_evidence"
  assert result.no_answer_reason == "invalid_citations"


@pytest.mark.parametrize(("source", "answer"), [
  ("Pojemność wynosi 12,5 ml.", "12"),
  ("The scale reads 12.5.", "5"),
  ("The temperature is −12 degrees.", "12"),
  ("The balance is 12.", "-12"),
  ("Use OPS-120.", "OPS-12"),
  ("Use OPS-12.", "12"),
  ("The label shows 12.", "ABC-12"),
  ("Use room 5 for 20 people.", "Room 5 can seat 25."),
  ("OPS-12 " + "Notes. " * 60 + "20 seats.", "OPS-12 can seat 20."),
])
def test_answer_rejects_mismatched_or_scattered_values(source, answer):
  result = _answer_with_source(source, answer)
  assert result.status == "insufficient_evidence"
  assert result.no_answer_reason == "invalid_citations"
  assert result.answer is None and not result.claims and not result.citations


@pytest.mark.parametrize(("source", "answer", "anchor"), [
  ("Earlier 12.5. " + "More. " * 60 + "Now 12.", "12", "Now 12."),
  ("Notes. " * 60 + "Do sali OPS-12 wejdzie 25 osób.", "Limit dla ops-12 to 25.", "OPS-12 wejdzie 25"),
  ("Notes. " * 60 + "Value: -12,5.", "It reads -12,5.", "-12,5"),
  ("Notes. " * 60 + "The room has 15 chairs and 3 tables.", "3 tables, 15 seats.", "15 chairs and 3"),
])
def test_answer_preview_keeps_all_generated_values(source, answer, anchor):
  result = _answer_with_source(source, answer)
  citation, = result.citations
  assert anchor in citation.excerpt and citation.excerpt in source
  assert len(citation.excerpt) <= 280
