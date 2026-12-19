from __future__ import annotations

from .hybrid import InvalidCandidateSet, validate_candidates
from .evidence import EvidenceRetriever
from .module_evidence import ModuleRetriever, separate_scope
from .procedure_lookup import procedure_lookup
from .answer_evidence import EXCERPT_LIMIT, answer_excerpt, exact_claims
from .gufo_profile import EXTRACTIVE_PROMPTS
from .identifiers import identifiers
from .models import (
  AccessScope,
  AnalyzeResult,
  Citation,
  GenerationMetadata,
  GenerationRequest,
  KnowledgeAnswerRequest,
  ReviewedAnswerRequest,
  KnowledgeAnswerResponse,
  RetrievalHit,
  RetrievalQuery,
  RetrievalSummary,
)
from ..generation.delta import InformationDeltaValidator, InformationDeltaViolation
from ..generation.models import InformationDelta, KnownStatement
from .errors import GenerationProviderError, InvalidGenerationOutput, RerankerUnavailable
from .ports import FallbackClassifier, GenerationProvider, KnowledgeReviewer, Retriever


QUADRANT_NAMES = {0: "Do Now", 1: "Delegate", 2: "Schedule", 3: "Delete"}


class RagAnalysisService:
  def __init__(
    self,
    retriever: Retriever,
    generator: GenerationProvider | None,
    fallback_classifier: FallbackClassifier,
    *,
    retrieval_limit: int = 6,
    score_threshold: float = 0.2,
    retrieval_version: str = "retrieval-v1",
    index_version: str = "index-v1",
    delta_validator: InformationDeltaValidator | None = None,
    knowledge_reviewer: KnowledgeReviewer | None = None,
    prefer_evidence_titles: bool = False,
    assemble_single_reviewed: bool = False,
    direct_knowledge: bool = False,
  ):
    self.direct_knowledge = direct_knowledge
    self.retriever = retriever
    self.knowledge_reviewer = knowledge_reviewer
    self.prefer_evidence_titles = prefer_evidence_titles
    self.assemble_single_reviewed = assemble_single_reviewed
    self.generator = generator
    self.fallback_classifier = fallback_classifier
    self.retrieval_limit = retrieval_limit
    self.score_threshold = score_threshold
    self.retrieval_version = retrieval_version
    self.index_version = index_version
    self.delta_validator = delta_validator

  @property
  def generation_enabled(self) -> bool:
    return self.generator is not None

  def analyze(
    self,
    task: str,
    scope: AccessScope,
    *,
    language: str = "en",
    known_state: list[KnownStatement] | None = None,
    previous_output_statements: list[KnownStatement] | None = None,
    freshness_requirement: str = "snapshot_sufficient",
  ) -> AnalyzeResult:
    try:
      hits, retrieval, _ = self._retrieve(task, scope, limit=self.retrieval_limit)
    except RerankerUnavailable:
      return self._fallback(task, RetrievalSummary(), "reranker_unavailable")
    return self._analyze_hits(
      task, hits, retrieval, language=language, known_state=known_state,
      previous_output_statements=previous_output_statements, freshness_requirement=freshness_requirement,
    )

  def analyze_for_evaluation(
    self, task: str, scope: AccessScope, *, language: str, project_id: str | None, limit: int,
  ) -> tuple[list[RetrievalHit], AnalyzeResult]:
    """Score the same scoped hits sent to generation. Propagate retrieval failures."""
    hits, summary, _ = self._retrieve(task, scope, limit=limit, project_id=project_id)
    return hits, self._analyze_hits(task, hits, summary, language=language)

  def _analyze_hits(
    self,
    task: str,
    hits: list[RetrievalHit],
    retrieval: RetrievalSummary,
    *,
    language: str,
    known_state: list[KnownStatement] | None = None,
    previous_output_statements: list[KnownStatement] | None = None,
    freshness_requirement: str = "snapshot_sufficient",
  ) -> AnalyzeResult:
    if freshness_requirement == "current_world_required":
      delta = InformationDelta(
        status="freshness_unverified",
        claims=[],
        summary_code="current_world_freshness_unverified",
      )
      return AnalyzeResult(
        mode="no_answer",
        explanation=self._delta_explanation(delta.status, language),
        citations=[],
        retrieval=retrieval,
        fallback_reason="current_world_freshness_unverified",
        information_delta=delta,
      )
    if not hits:
      return self._fallback(task, retrieval, "no_retrieval_hits")
    if self.generator is None or self.direct_knowledge:
      return self._fallback(task, retrieval, "generation_disabled")

    try:
      generation_request = GenerationRequest(
        task=task,
        context=hits,
        language=language,
        retrieval_version=self.retrieval_version,
        index_version=self.index_version,
        known_state=known_state,
        previous_output_statements=previous_output_statements,
        freshness_requirement=freshness_requirement,
      )
      generated = self.generator.generate(generation_request)
    except InvalidGenerationOutput as error:
      return self._fallback(task, retrieval, error.reason)
    except GenerationProviderError as error:
      return self._fallback(task, retrieval, error.reason)

    output = generated.output
    if generation_request.delta_requested or output.information_delta is not None:
      if self.delta_validator is None:
        return self._fallback(task, retrieval, "invalid_information_delta")
      try:
        self.delta_validator.validate(generation_request, output)
      except InformationDeltaViolation:
        return self._fallback(task, retrieval, "invalid_information_delta")
    generation = GenerationMetadata(
      execution_id=generated.execution_id,
      prompt_id=generated.prompt_id,
      prompt_version=generated.prompt_version,
      model_id=generated.model_id,
      model_revision=generated.model_revision,
      schema_version=generated.schema_version,
      language=generated.language,
      input_tokens=generated.input_tokens,
    )
    if output.status == "insufficient_evidence":
      explanation = output.explanation
      if output.information_delta is not None:
        explanation = self._delta_explanation(output.information_delta.status, language)
      return AnalyzeResult(
        mode="no_answer",
        explanation=explanation,
        citations=[],
        retrieval=retrieval,
        generation=generation,
        fallback_reason=output.no_answer_reason,
        information_delta=output.information_delta,
      )

    hit_by_id = {hit.chunk_id: hit for hit in hits}
    if not output.citations or any(
      chunk_id not in hit_by_id for chunk_id in output.citations
    ):
      return self._fallback(task, retrieval, "invalid_citations")

    citations = [
      Citation(
        chunk_id=hit.chunk_id,
        document_id=hit.document_id,
        source_uri=hit.source_uri,
        title=hit.title,
        excerpt=hit.text[:280],
        score=hit.score,
        content_version=hit.content_version,
      )
      for hit in (hit_by_id[chunk_id] for chunk_id in output.citations)
    ]
    explanation = output.explanation
    if output.information_delta is not None:
      explanation = self._delta_explanation(output.information_delta.status, language)
    return AnalyzeResult(
      mode="rag",
      quadrant=output.quadrant,
      quadrant_name=QUADRANT_NAMES[output.quadrant],
      confidence=output.confidence,
      explanation=explanation,
      citations=citations,
      retrieval=retrieval,
      generation=generation,
      information_delta=output.information_delta,
    )

  def retrieve_summary(self, query: str, scope: AccessScope) -> RetrievalSummary:
    _, summary, _ = self._retrieve(query, scope, limit=self.retrieval_limit)
    return summary

  def generation_status(self) -> dict[str, object]:
    if self.generator is None:
      return {"enabled": False, "state": "disabled", "failures": 0}
    status_getter = getattr(self.generator, "status", None)
    status = status_getter() if callable(status_getter) else {"state": "unknown"}
    return {"enabled": True, **status}

  def search(
    self,
    query: str,
    scope: AccessScope,
    *,
    limit: int = 5,
    project_id: str | None = None,
  ) -> dict:
    hits, retrieval, _ = self._retrieve(
      query, scope, limit=limit, project_id=project_id, search_only=True, knowledge=True,
    )
    return {
      "query": query,
      "answer": None,
      "citations": [self._citation(hit) for hit in hits],
      "retrieval": retrieval,
    }

  def answer(
    self,
    query: str,
    scope: AccessScope,
    *,
    language: str = "en",
    limit: int = 5,
    project_id: str | None = None,
    module_id: str | None = None,
  ) -> KnowledgeAnswerResponse:
    query, module_id = separate_scope(query, module_id)
    if not query:
      return self._knowledge_no_answer(RetrievalSummary(), "insufficient_context")
    try:
      hits, retrieval, context = self._retrieve(
        query, scope, limit=limit, project_id=project_id, knowledge=True, module_id=module_id)
    except RerankerUnavailable as error:
      return self._knowledge_no_answer(RetrievalSummary(), error.reason)
    if not hits:
      return self._knowledge_no_answer(retrieval, "no_retrieval_hits")
    if self.generator is None:
      return self._knowledge_no_answer(retrieval, "generation_disabled")

    try:
      request_type = KnowledgeAnswerRequest
      assemble = len(hits) > 1 or (self.assemble_single_reviewed
                                   and len(hits[0].text) <= EXCERPT_LIMIT)
      if (self.prefer_evidence_titles and not module_id and assemble
          and self.knowledge_reviewer is not None
          and getattr(self.generator, "knowledge_prompt_version", None) in EXTRACTIVE_PROMPTS):
        request_type = ReviewedAnswerRequest
      generated = self.generator.answer(request_type(
        task=query,
        context=hits,
        language=language,
        retrieval_version=self.retrieval_version,
        index_version=self.index_version,
      ))
    except InvalidGenerationOutput as error:
      return self._knowledge_no_answer(retrieval, error.reason)
    except GenerationProviderError as error:
      return self._knowledge_no_answer(retrieval, error.reason)

    output = generated.output
    generation = GenerationMetadata(
      execution_id=generated.execution_id,
      prompt_id=generated.prompt_id,
      prompt_version=generated.prompt_version,
      model_id=generated.model_id,
      model_revision=generated.model_revision,
      schema_version=generated.schema_version,
      language=generated.language,
      input_tokens=generated.input_tokens,
    )
    if output.status == "insufficient_evidence":
      return self._knowledge_no_answer(
        retrieval,
        output.no_answer_reason or "insufficient_context",
        generation=generation,
      )

    hit_by_id = {hit.chunk_id: hit for hit in hits}
    claim_citations = {
      citation_id for claim in output.claims for citation_id in claim.citation_ids
    }
    if (
      not output.answer
      or not output.claims
      or not output.citations
      or claim_citations != set(output.citations)
      or not claim_citations.issubset(hit_by_id.keys() & set(generated.context_chunk_ids))
    ):
      return self._knowledge_no_answer(retrieval, "invalid_citations")
    required = identifiers(query)
    extractive = generated.prompt_id == "knowledge-answer" and generated.prompt_version in EXTRACTIVE_PROMPTS
    if extractive:
      sources = {key: hit.text for key, hit in hit_by_id.items()}
      if not exact_claims(output, sources) or not required <= identifiers(output.answer):
        return self._knowledge_no_answer(retrieval, "invalid_citations", generation=generation)
      citations = [self._citation(hit_by_id[key]) for key in output.citations]
    else:
      citations = []
      for citation_id in output.citations:
        hit = hit_by_id[citation_id]
        excerpt = answer_excerpt(hit.text, output.answer, required)
        if excerpt is None:
          return self._knowledge_no_answer(retrieval, "invalid_citations")
        citations.append(self._citation(hit, excerpt=excerpt))
    located = procedure_lookup(query, hits) if extractive else None
    if located is not None:
      if not located or output.citations != [located[0].chunk_id]:
        return self._knowledge_no_answer(retrieval, "invalid_citations", generation=generation)
    elif self.knowledge_reviewer is not None:
      if not extractive and (len(output.claims) != 1 or len(citations) != 1
                             or output.claims[0].statement != output.answer
                             or output.claims[0].citation_ids != output.citations):
        return self._knowledge_no_answer(retrieval, "invalid_citations", generation=generation)
      try:
        others = tuple(text for key, text in context.items() if key not in claim_citations)
        excerpt = "\n".join(citation.excerpt for citation in citations)
        supported = self.knowledge_reviewer.supports(query, output.answer, excerpt, others)
      except RerankerUnavailable as error:
        return self._knowledge_no_answer(retrieval, error.reason, generation=generation)
      if supported is not True:
        return self._knowledge_no_answer(retrieval, "insufficient_context", generation=generation)
    return KnowledgeAnswerResponse(
      status="answered",
      answer=output.answer,
      claims=[claim.model_copy(update={"citation_ids": [
        getattr(hit_by_id[key], "parent_chunk_id", key) for key in claim.citation_ids
      ]}) for claim in output.claims],
      citations=citations,
      retrieval=retrieval,
      generation=generation,
    )

  def _retrieve(
    self,
    query: str,
    scope: AccessScope,
    *,
    limit: int,
    project_id: str | None = None,
    search_only: bool = False,
    knowledge: bool = False,
    module_id: str | None = None,
  ) -> tuple[list[RetrievalHit], RetrievalSummary, dict[str, str]]:
    request = RetrievalQuery(
      search_only=search_only,
      module_id=module_id,
      text=query,
      scope=scope,
      project_id=project_id,
      limit=limit,
      score_threshold=self.score_threshold,
    )
    extractive = getattr(self.generator, "knowledge_prompt_version", None) in EXTRACTIVE_PROMPTS
    base = self.retriever
    direct = knowledge and not search_only and self.direct_knowledge
    if not direct and (module_id or (knowledge and not search_only and extractive)):
      base = ModuleRetriever(base, prefer_titles=self.prefer_evidence_titles and not module_id)
    if knowledge and self.knowledge_reviewer is not None:
      reviewer = EvidenceRetriever(
        base, self.knowledge_reviewer.review,
        procedure_review=self.knowledge_reviewer.is_procedure_record,
        position_review=self.knowledge_reviewer.supports,
        sufficiency_check=self.knowledge_reviewer.sufficiency_check,
        joint_evidence=not search_only and extractive,
      )
      hits, context = reviewer.retrieve_with_context(request)
      if isinstance(base, ModuleRetriever):
        context = base.parents
    else:
      hits, context = base.retrieve(request), {}
      if direct:
        if len(hits) > request.limit:
          raise InvalidCandidateSet("Too many parent chunks")
        validate_candidates(request, hits)
        if module_id:
          hits = [hit for hit in hits if hit.module_id == module_id]
    return (
      hits,
      RetrievalSummary(
        hit_count=len(hits),
        top_score=hits[0].score if hits else None,
        embedding_version=hits[0].embedding_version if hits else None,
      ),
      context,
    )

  @staticmethod
  def _citation(hit, *, excerpt: str | None = None) -> Citation:
    return Citation(
      chunk_id=getattr(hit, "parent_chunk_id", hit.chunk_id),
      document_id=hit.document_id,
      source_uri=hit.source_uri,
      title=hit.title,
      excerpt=hit.text[:280] if excerpt is None else excerpt,
      score=hit.score,
      content_version=hit.content_version,
    )

  def _fallback(
    self,
    task: str,
    retrieval: RetrievalSummary,
    reason: str,
  ) -> AnalyzeResult:
    result = self.fallback_classifier.classify_task(task, use_rag=False)
    quadrant = int(result["quadrant"])
    return AnalyzeResult(
      mode="fallback",
      quadrant=quadrant,
      quadrant_name=str(result.get("quadrant_name") or QUADRANT_NAMES[quadrant]),
      confidence=float(result.get("confidence", 0.0)),
      explanation="Local classifier fallback; no grounded generated answer was returned.",
      citations=[],
      retrieval=retrieval,
      fallback_reason=reason,
    )

  @staticmethod
  def _knowledge_no_answer(
    retrieval: RetrievalSummary,
    reason: str,
    *,
    generation: GenerationMetadata | None = None,
  ) -> KnowledgeAnswerResponse:
    return KnowledgeAnswerResponse(
      status="insufficient_evidence",
      answer=None,
      claims=[],
      citations=[],
      retrieval=retrieval,
      generation=generation,
      no_answer_reason=reason,
    )

  @staticmethod
  def _delta_explanation(status: str, language: str) -> str:
    messages = {
      "pl": {
        "new_information": "Dostępny jest ugruntowany przyrost informacji.",
        "mixed": "Dostępny jest ugruntowany przyrost wraz z odniesieniem do znanego stanu.",
        "confirmation_only": "Źródła potwierdzają wyłącznie znane informacje.",
        "no_new_information": "Brak nowej ugruntowanej informacji względem przekazanego stanu.",
        "freshness_unverified": "Zamrożony korpus nie potwierdza aktualnego stanu świata.",
      },
      "en": {
        "new_information": "A grounded information delta is available.",
        "mixed": "A grounded delta is available alongside known-state references.",
        "confirmation_only": "The sources only confirm supplied known information.",
        "no_new_information": "No new grounded information exists relative to the supplied state.",
        "freshness_unverified": "The frozen corpus cannot verify the current state of the world.",
      },
    }
    return messages[language][status]
