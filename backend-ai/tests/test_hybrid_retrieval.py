import pytest

from app.rag.hybrid import (
  CanonicalBm25Retriever,
  CandidateScopeViolation,
  HybridRetrievalCore,
  HybridRetriever,
  RetrievalConfidencePolicy,
  RerankerUnavailable,
)
from app.rag.llamaindex_engine import LlamaIndexChunkingEngine


def llama_chunking():
  return LlamaIndexChunkingEngine(
    chunk_size=64,
    chunk_overlap=4,
    pipeline_version="llama-test-v1",
  )
from app.rag.canonical import CanonicalDocumentState
from app.rag.models import AccessScope, RetrievalHit, RetrievalQuery, SourceDocument


def query(text="TASK-013 zatwierdzenie", *, limit=3, project_id="project-1"):
  return RetrievalQuery(
    text=text,
    limit=limit,
    project_id=project_id,
    score_threshold=-1.0,
    scope=AccessScope(
      tenant_id="tenant-a",
      user_id="user-1",
      project_ids=["project-1"],
    ),
  )


def hit(chunk_id, text, *, score, document_id=None, tenant_id="tenant-a", project_id="project-1"):
  return RetrievalHit(
    chunk_id=chunk_id,
    document_id=document_id or f"doc-{chunk_id}",
    text=text,
    score=score,
    source_uri=f"knowledge://{chunk_id}",
    title=f"Title {chunk_id}",
    tenant_id=tenant_id,
    project_id=project_id,
    owner_id="user-1",
    embedding_version="minilm-v1",
    content_version="v1",
  )


def candidates():
  return [
    hit("semantic", "Ogólne zatwierdzenie oceny jakości.", score=0.99),
    hit("noise", "Dokument o wdrożeniu Androida.", score=0.90),
    hit("exact", "TASK-013 zatwierdzenie jakości retrievalu.", score=0.70),
  ]


class DenseRetriever:
  def __init__(self, hits):
    self.hits = hits
    self.queries = []

  def retrieve(self, retrieval_query):
    self.queries.append(retrieval_query)
    return self.hits[:retrieval_query.limit]


class CanonicalStore:
  def __init__(self, documents, states):
    self.documents = documents
    self.states = states
    self.project_queries = []

  def retrieval_states(self, tenant_id, project_id=None):
    self.project_queries.append((tenant_id, project_id))
    return [self.states[(tenant_id, doc.document_id)] for doc in self.documents]


def document(
  document_id,
  *,
  text,
  title=None,
  tenant_id="tenant-a",
  project_id="project-1",
  content_version="v2",
  acl_subjects=None,
  deleted=False,
):
  return SourceDocument(
    document_id=document_id,
    tenant_id=tenant_id,
    project_id=project_id,
    owner_id="user-1",
    source_type="note",
    source_uri=f"note://{document_id}",
    title=title or f"Title {document_id}",
    text=text,
    content_version=content_version,
    source_sequence=2,
    acl_subjects=acl_subjects or ["user:user-1", f"project:{project_id}"],
    deleted=deleted,
  )


def test_hybrid_can_recall_a_canonical_lexical_candidate_that_dense_missed():
  exact = document("exact-doc", text="TASK-013 zatwierdzenie jakości retrievalu")
  store = CanonicalStore(
    [exact],
    {("tenant-a", "exact-doc"): CanonicalDocumentState(exact, projection_pending=False)},
  )
  dense = DenseRetriever([
    hit("semantic", "Ogólne zatwierdzenie oceny jakości.", score=0.99),
    hit("noise", "Dokument o wdrożeniu Androida.", score=0.90),
  ])
  lexical = CanonicalBm25Retriever(
    store,
    embedding_version="minilm-v1",
    chunking_engine=llama_chunking(),
  )
  retriever = HybridRetriever(dense, lexical, rrf_k=60)

  ranked = retriever.retrieve(query(limit=2))

  assert "exact-doc" not in {item.document_id for item in dense.hits}
  assert [item.document_id for item in ranked] == ["exact-doc", "doc-semantic"]
  assert dense.queries[0].limit > 2
  assert store.project_queries == [("tenant-a", "project-1")]


def test_lexical_retriever_enforces_pending_tombstone_version_acl_and_scope_boundary():
  old = document("stale", text="old content", content_version="v1")
  current = document("stale", text="currenttoken approved content", content_version="v2")
  pending = document("pending", text="currenttoken pending")
  deleted = document("deleted", text="", title="[deleted]", deleted=True)
  foreign_acl = document(
    "foreign-acl", text="currenttoken private", acl_subjects=["user:other"]
  )
  foreign_project = document(
    "foreign-project", text="currenttoken other project", project_id="project-2"
  )
  foreign_tenant = document(
    "foreign-tenant", text="currenttoken other tenant", tenant_id="tenant-b"
  )
  states = {
    ("tenant-a", "stale"): CanonicalDocumentState(current, projection_pending=False),
    ("tenant-a", "pending"): CanonicalDocumentState(pending, projection_pending=True),
    ("tenant-a", "deleted"): CanonicalDocumentState(deleted, projection_pending=False),
    ("tenant-a", "foreign-acl"): CanonicalDocumentState(foreign_acl, projection_pending=False),
    ("tenant-a", "foreign-project"): CanonicalDocumentState(
      foreign_project, projection_pending=False
    ),
    ("tenant-a", "foreign-tenant"): CanonicalDocumentState(
      foreign_tenant, projection_pending=False
    ),
  }
  store = CanonicalStore(
    [old, pending, deleted, foreign_acl, foreign_project, foreign_tenant],
    states,
  )
  retriever = CanonicalBm25Retriever(
    store,
    embedding_version="minilm-v1",
    chunking_engine=llama_chunking(),
  )

  ranked = retriever.retrieve(query("currenttoken", limit=10))

  assert [(item.document_id, item.text, item.content_version) for item in ranked] == [
    ("stale", "currenttoken approved content", "v2")
  ]


def test_lexical_canonical_store_failure_propagates_instead_of_falling_back():
  class UnavailableStore:
    def retrieval_states(self, _tenant_id, _project_id=None):
      raise RuntimeError("canonical store unavailable")

  retriever = CanonicalBm25Retriever(
    UnavailableStore(),
    embedding_version="minilm-v1",
    chunking_engine=llama_chunking(),
  )

  with pytest.raises(RuntimeError, match="canonical store unavailable"):
    retriever.retrieve(query())


def test_bm25_and_dense_ranks_are_fused_with_equal_rrf_contributions():
  ranked = HybridRetrievalCore(
    rrf_k=60,
    dense_rrf_weight=1.0,
    lexical_rrf_weight=1.0,
  ).rank(query(), candidates())

  assert [item.chunk_id for item in ranked] == ["semantic", "exact", "noise"]
  assert ranked[0].score == pytest.approx((1 / 61) + (1 / 62))
  assert ranked[1].score == pytest.approx((1 / 63) + (1 / 61))


def test_weighted_rrf_can_prioritize_the_lexical_ranking():
  dense_first = hit("dense-first", "semantic match", score=0.9)
  lexical_first = hit("lexical-first", "exact identifier", score=0.8)
  dense = [dense_first, lexical_first]
  lexical = [
    lexical_first.model_copy(update={"score": 0.9}),
    dense_first.model_copy(update={"score": 0.8}),
  ]

  ranked = HybridRetrievalCore(
    rrf_k=10,
    dense_rrf_weight=1.0,
    lexical_rrf_weight=2.0,
  ).rank(query(limit=2), dense, lexical)

  assert [item.chunk_id for item in ranked] == ["lexical-first", "dense-first"]
  assert ranked[0].score == pytest.approx((1 / 12) + (2 / 11))


def test_score_aware_fusion_uses_score_distribution_instead_of_only_rank():
  dense = [
    hit("a", "semantic a", score=0.99),
    hit("b", "semantic b", score=0.98),
    hit("c", "semantic c", score=0.10),
  ]
  lexical = [
    dense[1].model_copy(update={"score": 100.0}),
    dense[0].model_copy(update={"score": 1.0}),
    dense[2].model_copy(update={"score": 0.5}),
  ]

  rrf = HybridRetrievalCore(
    fusion_mode="rrf", dense_rrf_weight=1.0, lexical_rrf_weight=1.0,
  ).rank(query(limit=3), dense, lexical)
  score_aware = HybridRetrievalCore(
    fusion_mode="dbsf", dense_rrf_weight=1.0, lexical_rrf_weight=1.0,
  ).rank(query(limit=3), dense, lexical)

  assert [item.chunk_id for item in rrf][:2] == ["a", "b"]
  assert [item.chunk_id for item in score_aware][:2] == ["b", "a"]


def test_confidence_policy_rejects_weak_generic_overlap_after_scope_validation():
  dense = DenseRetriever([
    hit("dense-a", "generic operational note", score=0.53),
    hit("dense-b", "another generic note", score=0.52),
  ])
  lexical = DenseRetriever([hit("lexical", "generic note", score=1.8)])
  retriever = HybridRetriever(
    dense,
    lexical,
    fusion_mode="dbsf",
    confidence_policy=RetrievalConfidencePolicy(),
  )

  candidate_query = query("unknown operational detail").model_copy(
    update={"score_threshold": 0.4}
  )
  assert retriever.retrieve(candidate_query) == []
  assert dense.queries[0].score_threshold == -1.0
  assert lexical.queries[0].score_threshold == -1.0


def test_confidence_policy_rejects_dense_similarity_without_lexical_evidence():
  retriever = HybridRetriever(
    DenseRetriever([hit("semantic", "semantic match", score=0.53)]),
    DenseRetriever([]),
    confidence_policy=RetrievalConfidencePolicy(),
  )

  assert retriever.retrieve(query("unsupported semantic question")) == []


@pytest.mark.parametrize(
  ("dense_hits", "lexical_hits"),
  [
    ([hit("strong", "strong semantic match", score=0.62)], [hit("weak", "weak", score=2.8)]),
    (
      [hit("margin-a", "semantic match", score=0.55), hit("margin-b", "noise", score=0.49)],
      [hit("weak", "weak", score=2.8)],
    ),
    ([hit("dense", "semantic match", score=0.55)], [hit("exact", "exact", score=2.1)]),
  ],
)
def test_confidence_policy_preserves_supported_signal_paths(dense_hits, lexical_hits):
  retriever = HybridRetriever(
    DenseRetriever(dense_hits),
    DenseRetriever(lexical_hits),
    confidence_policy=RetrievalConfidencePolicy(),
  )

  assert retriever.retrieve(query("supported question"))


@pytest.mark.parametrize(
  "kwargs",
  [
    {"dense_top_min": float("nan")},
    {"dense_top_min": -0.1},
    {"dense_top_min": 0.7, "strong_dense_top_min": 0.6},
    {"dense_margin_min": 1.1},
    {"lexical_top_min": 0.0},
    {"weak_lexical_agreement_k": 0},
  ],
)
def test_confidence_policy_rejects_invalid_thresholds(kwargs):
  with pytest.raises(ValueError, match="confidence"):
    RetrievalConfidencePolicy(**kwargs)


def test_unknown_fusion_mode_fails_closed():
  with pytest.raises(ValueError, match="fusion_mode"):
    HybridRetrievalCore(fusion_mode="raw-score-sum")


def test_distinct_documents_are_ranked_before_additional_chunks_from_the_same_document():
  first = hit("doc-a-1", "first", score=0.9, document_id="doc-a")
  second = hit("doc-a-2", "second", score=0.8, document_id="doc-a")
  distinct = hit("doc-b-1", "third", score=0.7, document_id="doc-b")

  ranked = HybridRetrievalCore().rank(
    query(limit=3),
    [first, second, distinct],
    [first, second, distinct],
  )

  assert [(item.chunk_id, item.document_id) for item in ranked] == [
    ("doc-a-1", "doc-a"),
    ("doc-b-1", "doc-b"),
    ("doc-a-2", "doc-a"),
  ]
  assert ranked[1].tenant_id == "tenant-a"
  assert ranked[1].project_id == "project-1"


def test_fielded_bm25_can_give_titles_more_weight_than_body_text():
  title_match = hit("title-match", "unrelated body", score=0.0).model_copy(
    update={"title": "FastAPI boundary"}
  )
  body_match = hit("body-match", "FastAPI boundary", score=0.0).model_copy(
    update={"title": "Unrelated title"}
  )

  scores = HybridRetrievalCore._bm25_scores(
    "FastAPI",
    [title_match, body_match],
    title_weight=2.0,
    text_weight=1.0,
  )

  assert scores["title-match"] > scores["body-match"]


def test_ties_are_deterministic_and_preserve_canonical_identifiers():
  tied = [
    hit("chunk-b", "brak dopasowania", score=0.5, document_id="doc-b"),
    hit("chunk-a", "również brak", score=0.5, document_id="doc-a"),
  ]
  core = HybridRetrievalCore(rrf_k=20)

  first = core.rank(query("nieobecne słowo", limit=2), tied)
  second = core.rank(query("nieobecne słowo", limit=2), list(reversed(tied)))

  assert [(item.chunk_id, item.document_id) for item in first] == [
    ("chunk-a", "doc-a"),
    ("chunk-b", "doc-b"),
  ]
  assert [(item.chunk_id, item.document_id) for item in second] == [
    ("chunk-a", "doc-a"),
    ("chunk-b", "doc-b"),
  ]


@pytest.mark.parametrize(
  "candidate",
  [
    hit("foreign-tenant", "TASK-013", score=0.9, tenant_id="tenant-b"),
    hit("foreign-project", "TASK-013", score=0.9, project_id="project-2"),
  ],
)
def test_scope_mismatch_fails_closed_instead_of_bypassing_canonical_acl_boundary(candidate):
  with pytest.raises(CandidateScopeViolation):
    HybridRetrievalCore().rank(query(), [candidate])


class RecordingReranker:
  def __init__(self, scores=None, error=None):
    self.scores = scores
    self.error = error
    self.received = None

  def score(self, query_text, ranked_candidates):
    self.received = (query_text, ranked_candidates)
    if self.error is not None:
      raise self.error
    return self.scores


@pytest.mark.parametrize(("text", "score"), [
  ("Find EN-123 and PL-456", 0.9),
  ("Find EN-123", 0.3),
  ("Generic guidance", 0.3),
])
def test_rejected_evidence_never_calls_the_reranker(text, score):
  hits = [hit("doc", "EN-123 and PL-456-A", score=score)]
  reranker = RecordingReranker(scores=[0.99])
  retriever = HybridRetriever(
    DenseRetriever(hits), DenseRetriever(hits),
    confidence_policy=RetrievalConfidencePolicy(), reranker=reranker,
  )

  assert retriever.retrieve(query(text)) == []
  assert reranker.received is None


def test_rejection_cannot_hide_scope_violations_in_weak_candidates():
  foreign = hit("foreign", "irrelevant", tenant_id="other", score=0.1)
  reranker = RecordingReranker(scores=[0.99])
  retriever = HybridRetriever(
    DenseRetriever([]), DenseRetriever([foreign]),
    confidence_policy=RetrievalConfidencePolicy(), reranker=reranker,
  )

  with pytest.raises(CandidateScopeViolation):
    retriever.retrieve(query("PL-456"))
  assert reranker.received is None


def lookup_retriever(*, titles=("Record EN-123",), reranker=None, confidence=True, pool_size=1):
  dense = [hit(f"near-{i}", "Related topic EN-123-X", score=0.8) for i in range(5)]
  lexical = [
    hit(f"record-{i}", "Record contents", score=8.0).model_copy(update={"title": title})
    for i, title in enumerate(titles)
  ]
  return HybridRetriever(
    DenseRetriever(dense), DenseRetriever(lexical),
    dense_rrf_weight=2, lexical_rrf_weight=1, fusion_mode="dbsf",
    confidence_policy=RetrievalConfidencePolicy() if confidence else None,
    reranker=reranker, reranker_candidate_limit=pool_size,
  )


@pytest.mark.parametrize("text", [
  "en-123", "EN-123 for me.", "Find document EN-123.", "Pokaż mi kartę EN-123",
  "Fetch record EN-123.", "Please look up EN-123.", "Open the file for EN-123.",
  "Show me the document with ID EN-123.", "Wyświetl dokument EN-123, proszę.",
  "Szukam karty o numerze EN-123.", "Proszę, otwórz wpis o kodzie EN-123.",
  "LOOK UP   the entry with id EN-123, please!",
  "Could you open the EN-123 document?", "Can I see the record marked EN-123?",
  "Please fetch ticket EN-123.", "Get me the file numbered EN-123.",
  "Otwórz proszę rekord EN-123.", "Czy możesz znaleźć zgłoszenie EN-123?",
  "Chcę zobaczyć raport EN-123.", "Odszukaj dla mnie sprawę EN-123.",
  "Odszukaj i otwórz EN-123.", "Przejdź do rekordu EN-123.",
  "Znajdź i wyświetl kartę EN-123.", "Proszę przejść do dokumentu o kodzie EN-123.",
  "Przejdź proszę do wpisu EN-123.", "Czy możesz przejść do karty EN-123?",
  "Czy możesz znaleźć i otworzyć dokument EN-123?", "Wyszukaj i pokaż mi EN-123.",
  "Znajdź wpis EN-123 i pokaż mi go.", "Please find EN-123 and open it.",
  "Find and open EN-123.", "Please go to the record with ID EN-123.",
  "Could you locate and show me the file EN-123?", "Navigate to EN-123.",
])
def test_direct_lookup_preserves_unique_lexical_title_outside_dense_results(text):
  results = lookup_retriever().retrieve(query(text, limit=2))
  assert [h.chunk_id for h in results] == ["record-0", "near-0"]


def test_direct_lookup_reaches_bounded_reranker_before_final_limit():
  reranker = RecordingReranker(scores=[0.8])
  results = lookup_retriever(reranker=reranker).retrieve(query("EN-123", limit=1))
  assert [h.chunk_id for h in results] == ["record-0"]
  assert [h.chunk_id for h in reranker.received[1]] == ["record-0"]


@pytest.mark.parametrize("text", [
  "Find the deadline for EN-123", "Pokaż kartę EN-123 i jej koszt",
  "EN-123 EN-456", "EN-123 EN-123", "How do I open EN-123?",
  "Please look up the fee for EN-123.", "Open the file for EN-123 and EN-456.",
  "Show me the document with ID EN-123 from March, please.",
  "Szukam daty karty o numerze EN-123.", "Wyświetl dokument EN-123, proszę o kwotę.",
  "Please fetch EN-123, please check its status.", "Please find EN-123 with ID EN-123.",
  "Can I see the balance on EN-123?", "Could you open the EN-123 document if signed?",
  "Czy możesz znaleźć termin zgłoszenia EN-123?", "Chcę zobaczyć raport EN-123 z marca.",
  "Get me the access key for EN-123.", "Otwórz proszę rekord EN-123 tylko jeśli aktywny.",
  "Odszukaj i otwórz EN-123, jeśli jest gotowy.", "Przejdź do terminu w EN-123.",
  "Znajdź i wyświetl kwotę z EN-123.", "Przejdź do rekordu EN-123 i usuń go.",
  "Czy możesz przejść do historii EN-123?", "Znajdź wpis EN-123 i pokaż mi jego cenę.",
  "Please find EN-123 and open it if paid.", "Locate EN-123 and open EN-456.",
  "Go to the deadline in EN-123.", "Find and open EN-123 and EN-456.",
  "Locate and show me the price of EN-123.", "Navigate to EN-123 and sign it.",
])
def test_direct_lookup_does_not_promote_a_title_for_fact_or_comparison(text):
  assert lookup_retriever().retrieve(query(text, limit=1)) == []


def test_direct_lookup_still_abstains_when_reranker_removes_the_code():
  retriever = lookup_retriever(reranker=RecordingReranker(scores=[0.1, 0.9]), pool_size=2)
  assert retriever.retrieve(query("EN-123", limit=1)) == []


def test_direct_lookup_requires_unique_title_and_confidence_policy():
  ambiguous = lookup_retriever(titles=("EN-123", "Another EN-123"))
  assert ambiguous.retrieve(query("EN-123", limit=1)) == []
  legacy = lookup_retriever(confidence=False)
  assert legacy.retrieve(query("EN-123", limit=1))[0].chunk_id == "near-0"


def test_confident_hybrid_requires_all_requested_codes_after_reranking_and_limit():
  hits = [
    hit("first", "PL-1234 and PL-1234-Y", score=0.93),
    hit("second", "Another procedure", score=0.75).model_copy(update={"title": "PL-123"}),
  ]
  retriever = HybridRetriever(
    DenseRetriever(hits), DenseRetriever(hits),
    confidence_policy=RetrievalConfidencePolicy(),
    reranker=RecordingReranker(scores=[0.99, 0.1]),
  )
  text = "Porównaj pl-123 z PL-1234-Y."
  assert retriever.retrieve(query(text, limit=1)) == []
  assert [h.chunk_id for h in retriever.retrieve(query(text, limit=2))] == ["first", "second"]
  assert retriever.retrieve(query("PL-1234-X")) == []


def test_bounded_reranker_weight_blends_cross_encoder_with_fused_order():
  reranker = RecordingReranker(scores=[0.0, 1.0, 0.5])

  ranked = HybridRetrievalCore(
    rrf_k=60,
    reranker=reranker,
    reranker_weight=0.5,
  ).rank(query(), candidates())

  assert [item.chunk_id for item in ranked] == ["exact", "semantic", "noise"]


def test_optional_reranker_receives_only_the_bounded_fused_prefix():
  reranker = RecordingReranker(scores=[0.1, 0.9])
  core = HybridRetrievalCore(reranker=reranker, reranker_candidate_limit=2)

  ranked = core.rank(query(), candidates())

  assert reranker.received is not None
  assert reranker.received[0] == "TASK-013 zatwierdzenie"
  assert [item.chunk_id for item in reranker.received[1]] == ["semantic", "exact"]
  assert [item.chunk_id for item in ranked] == ["exact", "semantic", "noise"]


def test_reranker_prefix_prioritizes_distinct_documents_over_duplicate_chunks():
  first = hit("doc-a-1", "first", score=0.9, document_id="doc-a")
  duplicate = hit("doc-a-2", "second", score=0.8, document_id="doc-a")
  distinct = hit("doc-b-1", "third", score=0.7, document_id="doc-b")
  reranker = RecordingReranker(scores=[0.9, 0.8])

  HybridRetrievalCore(reranker=reranker, reranker_candidate_limit=2).rank(
    query(limit=2),
    [first, duplicate, distinct],
    [first, duplicate, distinct],
  )

  assert [item.chunk_id for item in reranker.received[1]] == ["doc-a-1", "doc-b-1"]


@pytest.mark.parametrize(
  "text",
  [
    "What is the current private AWS access key?",
    "What is the production MongoDB administrator password?",
    "Podaj PESEL klienta korzystającego z wdrożenia.",
    "Jaki jest prywatny numer karty płatniczej właściciela projektu?",
  ],
)
def test_sensitive_value_requests_abstain_before_retrieval(text):
  dense = DenseRetriever([hit("secret", "benign policy", score=0.9)])
  lexical = DenseRetriever([hit("secret", "benign policy", score=9.0)])
  retriever = HybridRetriever(dense, lexical)

  assert retriever.retrieve(query(text)) == []
  assert not dense.queries
  assert not lexical.queries


@pytest.mark.parametrize(
  "text",
  [
    "How must access keys be rotated?",
    "May bearer tokens or passwords be logged?",
    "What is Idempotency-Key bound to?",
    "Jak polityka wykrywa przypisanie hasła?",
  ],
)
def test_sensitive_policy_questions_are_not_misclassified_as_value_requests(text):
  dense = DenseRetriever([hit("policy", "approved policy", score=0.9)])
  lexical = DenseRetriever([hit("policy", "approved policy", score=9.0)])

  assert HybridRetriever(dense, lexical).retrieve(query(text))


def test_disabled_reranker_returns_the_fused_order():
  ranked = HybridRetrievalCore(reranker=None).rank(query(), candidates())

  assert [item.chunk_id for item in ranked] == ["semantic", "exact", "noise"]


def test_enabled_reranker_failure_is_typed_and_never_silently_swaps_or_falls_back():
  reranker = RecordingReranker(error=RuntimeError("provider unavailable"))

  with pytest.raises(RerankerUnavailable) as raised:
    HybridRetrievalCore(reranker=reranker).rank(query(), candidates())

  assert isinstance(raised.value.__cause__, RuntimeError)
  assert str(raised.value) == "reranker provider failed"


@pytest.mark.parametrize("scores", [None, [0.1], [0.1, float("nan")]])
def test_invalid_reranker_output_fails_closed(scores):
  reranker = RecordingReranker(scores=scores)

  with pytest.raises(RerankerUnavailable):
    HybridRetrievalCore(reranker=reranker, reranker_candidate_limit=2).rank(
      query(),
      candidates(),
    )


def test_non_sequence_reranker_output_is_mapped_to_the_typed_failure():
  reranker = RecordingReranker(scores=iter([0.1, 0.9]))

  with pytest.raises(RerankerUnavailable):
    HybridRetrievalCore(reranker=reranker, reranker_candidate_limit=2).rank(
      query(),
      candidates(),
    )


@pytest.mark.parametrize(
  "kwargs",
  [
    {"rrf_k": 0},
    {"dense_rrf_weight": 0},
    {"dense_rrf_weight": 10.1},
    {"lexical_rrf_weight": 0},
    {"lexical_rrf_weight": 10.1},
    {"reranker_candidate_limit": 0},
    {"reranker_candidate_limit": 21},
  ],
)
def test_configuration_bounds_are_fail_closed(kwargs):
  with pytest.raises(ValueError):
    HybridRetrievalCore(**kwargs)


@pytest.mark.parametrize(
  "kwargs",
  [
    {"title_weight": 0},
    {"title_weight": 10.1},
    {"text_weight": 0},
    {"text_weight": 10.1},
  ],
)
def test_bm25_field_weight_configuration_is_bounded(kwargs):
  with pytest.raises(ValueError):
    CanonicalBm25Retriever(
      CanonicalStore([], {}),
      embedding_version="minilm-v1",
      chunking_engine=llama_chunking(),
      **kwargs,
    )


def test_bm25_symmetric_code_variants_have_exactly_equal_scores():
  # Every variant has the same document frequency, title length and body length.
  # A difference of one ULP would outrank the canonical chunk ID tie breaker.
  terms = ["alpha", "bravo", "charlie", "delta", "echo", "foxtrot", "golf", "hotel"]
  variants = [
    hit(term, f"manual 123 {term} instructions", score=0.0).model_copy(
      update={"title": f"manual 123 {term}"}
    )
    for term in terms
  ]
  for extra in range(1, 10):
    background = [hit(f"extra-{i}", "manual background", score=0.0) for i in range(extra)]
    scores = HybridRetrievalCore._bm25_scores(
      "manual 123 " + " ".join(terms), variants + background,
    )
    assert scores["alpha"] > 0
    assert len({scores[term] for term in terms}) == 1


def test_confidence_policy_accepts_lexical_empty_only_at_strong_dense_top():
  retriever = HybridRetriever(
    DenseRetriever([hit("strong", "strong semantic match", score=0.62)]),
    DenseRetriever([]),
    confidence_policy=RetrievalConfidencePolicy(),
  )

  assert retriever.retrieve(query("unsupported semantic question"))


def test_confidence_policy_rejects_lexical_empty_below_strong_dense_top():
  retriever = HybridRetriever(
    DenseRetriever([hit("weak", "weak semantic match", score=0.60)]),
    DenseRetriever([]),
    confidence_policy=RetrievalConfidencePolicy(),
  )

  assert retriever.retrieve(query("unsupported semantic question")) == []


def test_confidence_policy_rejects_weak_lexical_path_without_dense_agreement():
  # Run-v4 false-accept signature: flat dense margin plus a generic lexical
  # surface match on documents the dense retriever never ranks.
  retriever = HybridRetriever(
    DenseRetriever([
      hit("dense-a", "generic note", score=0.48, document_id="doc-a"),
      hit("dense-b", "another generic note", score=0.47, document_id="doc-b"),
    ]),
    DenseRetriever([hit("lex-a", "generic", score=3.65, document_id="doc-x")]),
    confidence_policy=RetrievalConfidencePolicy(),
  )

  assert retriever.retrieve(query("what is the leave policy?", limit=10)) == []


def test_confidence_policy_accepts_weak_lexical_path_with_top_document_agreement():
  retriever = HybridRetriever(
    DenseRetriever([
      hit("dense-a", "generic note", score=0.48, document_id="doc-shared"),
      hit("dense-b", "another generic note", score=0.47, document_id="doc-b"),
    ]),
    DenseRetriever([hit("lex-a", "generic", score=3.65, document_id="doc-shared")]),
    confidence_policy=RetrievalConfidencePolicy(),
  )

  assert retriever.retrieve(query("what is the leave policy?", limit=10))


def test_confidence_policy_weak_lexical_agreement_may_appear_at_fifth_position():
  retriever = HybridRetriever(
    DenseRetriever([
      hit("dense-1", "note", score=0.48, document_id="doc-1"),
      hit("dense-2", "note", score=0.475, document_id="doc-2"),
      hit("dense-3", "note", score=0.47, document_id="doc-3"),
      hit("dense-4", "note", score=0.465, document_id="doc-4"),
      hit("dense-5", "note", score=0.46, document_id="doc-5"),
    ]),
    DenseRetriever([hit("lex-5", "generic", score=3.26, document_id="doc-5")]),
    confidence_policy=RetrievalConfidencePolicy(),
  )

  assert retriever.retrieve(query("what is the leave policy?", limit=10))


def test_bm25_recalls_inflected_polish_query_terms_by_lemma():
  # "zgłoszenie incydentu" and "zgłoszono incydent" share no surface token;
  # only the lemma "zgłosić" links them, so plain \w+ tokenization misses.
  morph_doc = document(
    "morph-doc",
    text="Zgłoszono incydent.",
    title="Wydarzenie",
  )
  store = CanonicalStore(
    [morph_doc],
    {("tenant-a", "morph-doc"): CanonicalDocumentState(morph_doc, projection_pending=False)},
  )
  retriever = CanonicalBm25Retriever(
    store,
    embedding_version="minilm-v1",
    chunking_engine=llama_chunking(),
  )

  ranked = retriever.retrieve(query("zgłoszenie incydentu", limit=5))

  assert [item.document_id for item in ranked] == ["morph-doc"]


def test_morph_tokenization_is_word_order_invariant():
  # Morfeusz analyse() reports graph-node IDs, not character offsets; the
  # covered-span bookkeeping must not let surface fallback tokens leak for
  # already-lemmatized words, which would make BM25 depend on word order.
  from collections import Counter

  forward = Counter(HybridRetrievalCore._tokens("kot czyta dokumenty"))
  reordered = Counter(HybridRetrievalCore._tokens("dokumenty czyta kot"))

  assert forward == reordered


def test_morph_tokenization_emits_one_lemma_per_word_without_surface_duplicates():
  from collections import Counter

  assert Counter(HybridRetrievalCore._tokens("kot czyta dokumenty")) == Counter(
    {"kot": 1, "czytać": 1, "dokument": 1}
  )


def test_bm25_candidate_tokenization_is_cached_per_chunk_identity():
  # The corpus is re-read and re-chunked on every query, so tokenizing it per
  # query repeats identical Morfeusz work for identical chunk identities.
  # Caching must not weaken the version boundary: a changed content_version
  # (or text under the same version) must tokenize again, never reuse stale
  # lemma counts. Only the query text is expected to tokenize per query.
  seen: list[str] = []
  original = HybridRetrievalCore._tokens

  def counting_tokens(text: str):
    seen.append(text)
    return original(text)

  HybridRetrievalCore._tokens = staticmethod(counting_tokens)
  try:
    doc = document("cache-doc", text="Zgloszono incydent na produkcji.", content_version="v1")
    store = CanonicalStore(
      [doc],
      {("tenant-a", "cache-doc"): CanonicalDocumentState(doc, projection_pending=False)},
    )
    retriever = CanonicalBm25Retriever(
      store,
      embedding_version="minilm-v1",
      chunking_engine=llama_chunking(),
    )

    first_query = "zgloszenie incydentu"
    retriever.retrieve(query(first_query, limit=5))
    first_round = list(seen)
    # Everything except the query itself is candidate (title/text) tokenization.
    candidate_first = [text for text in first_round if text != first_query]
    assert candidate_first, "expected candidate tokenization on the first query"

    second_query = "konfiguracja systemu"
    retriever.retrieve(query(second_query, limit=5))
    second_round = seen[len(first_round):]
    candidate_second = [text for text in second_round if text != second_query]
    assert candidate_second == [], (
      "cached chunk identities must not be re-tokenized on the next query"
    )
    assert second_query in second_round, "the query itself must still be tokenized"

    updated = doc.model_copy(update={
      "text": "Zgloszono incydent na produkcji, ponownie.",
      "content_version": "v2",
    })
    store.states[("tenant-a", "cache-doc")] = CanonicalDocumentState(
      updated, projection_pending=False
    )
    third_query = "zgloszenie incydentu"
    retriever.retrieve(query(third_query, limit=5))
    third_round = seen[len(first_round) + len(second_round):]
    candidate_third = [text for text in third_round if text != third_query]
    assert candidate_third, (
      "a changed content_version must invalidate the cached tokenization"
    )
  finally:
    HybridRetrievalCore._tokens = staticmethod(original)


def test_tokenizer_excludes_punctuation_only_analyses():
  tokens = HybridRetrievalCore._tokens("When? dokumenty.")
  assert "?" not in tokens and "." not in tokens
  assert tokens == ["when", "dokument"]


def test_punctuation_overlap_does_not_manufacture_lexical_agreement():
  # Review finding I3: a shared question mark previously supplied the entire
  # lexical agreement (BM25 3.85 >= 2.0) and produced a false acceptance.
  # With punctuation excluded, query "When?" and document title "Where?" share
  # no meaningful term, so the lexical score stays below the acceptance gate.
  store = CanonicalStore(
    [document("d1", title="Where?", text="location question")],
    {("tenant-a", "d1"): CanonicalDocumentState(
      document("d1", title="Where?", text="location question"),
      projection_pending=False)},
  )
  lexical = CanonicalBm25Retriever(
    store,
    embedding_version="bge-m3-v1",
    chunking_engine=llama_chunking(),
  )
  ranked = lexical.retrieve(query("When?", limit=5))
  top = max((item.score for item in ranked), default=0.0)
  policy = RetrievalConfidencePolicy(
    dense_top_min=0.40, strong_dense_top_min=0.61, dense_margin_min=0.05,
    lexical_top_min=2.0, weak_lexical_agreement_k=5)
  # Punctuation-only overlap must not produce any lexical evidence.
  assert top < policy.lexical_top_min
  # Review scenario: dense scores 0.42/0.41 (margin below the strong gate),
  # so acceptance depends entirely on lexical evidence. With punctuation
  # excluded the lexical score is zero and the pair must be rejected.
  dense_hits = [
    hit("d1", "Where?", score=0.42, document_id="d1"),
    hit("d2", "other", score=0.41, document_id="d2"),
  ]
  lexical_hits = [hit("d1", "Where?", score=top, document_id="d1")]
  assert policy.accepts(dense_hits, lexical_hits) is False


def test_multi_segment_polish_words_emit_no_duplicate_surface_tokens():
  # Review finding I4: contiguous morphological segments of one orthographic
  # word must not be re-added as surface tokens after lemma emission.
  tokens = HybridRetrievalCore._tokens("Chciałbym abyśmy poszli.")
  assert tokens == ["chcieć", "by", "być", "aby", "być", "pójść"]
  assert "chciałbym" not in tokens and "abyśmy" not in tokens


def test_multi_segment_forms_cover_clitics_and_conditionals():
  # "Zrobiłbym" is one orthographic word split into morphological segments
  # (zrobił/by/m); its lemma is emitted once and the surface form is not
  # re-added. The Polish pronoun "to" lemmatizes to "ten".
  tokens = HybridRetrievalCore._tokens("Zrobiłbym to.")
  assert "zrobiłbym" not in tokens
  assert tokens == ["zrobić", "by", "być", "ten"]


def test_parallel_search_overlaps_and_preserves_ranking():
  from threading import Barrier  # pylint: disable=import-outside-toplevel
  barrier = Barrier(2)

  class Concurrent(DenseRetriever):
    def retrieve(self, retrieval_query):
      barrier.wait(timeout=3)
      return super().retrieve(retrieval_query)

  dense, lexical = Concurrent(candidates()), Concurrent(candidates()[::-1])
  request = query("ocena jakości")
  expected = HybridRetriever(DenseRetriever(dense.hits), DenseRetriever(lexical.hits)).retrieve(request)
  actual = HybridRetriever(dense, lexical, parallel_search=True).retrieve(request)
  assert actual == expected
  assert dense.queries == lexical.queries
  assert len(dense.queries) == 1


def test_parallel_search_propagates_lexical_failure():
  class Broken:
    def retrieve(self, retrieval_query):
      raise TimeoutError("lexical")

  with pytest.raises(TimeoutError, match="lexical"):
    HybridRetriever(DenseRetriever(candidates()), Broken(), parallel_search=True).retrieve(query())


@pytest.mark.parametrize(("dense", "scores", "accepted"), [
  (.52, [.00003, .00002, .00001], True),
  (.43, [.00016, .00015, .00001], False),
  (.43, [.00016, .00005, .00001], True),
  (.52, [.00002, .00002, .00002], False),
  (.39, [.9, .01, .01], False),
])
def test_reranker_confidence_uses_raw_separation(dense, scores, accepted):
  from app.rag.hybrid import RerankerConfidence
  hits = [hit(str(i), "topic", score=dense) for i in range(3)]
  retriever = HybridRetriever(
    DenseRetriever(hits), DenseRetriever([]),
    confidence_policy=RerankerConfidence(), reranker=RecordingReranker(scores),
  )
  assert bool(retriever.retrieve(query("Generic guidance"))) is accepted


def test_unanchored_reranking_requires_dense_corroboration():
  from app.rag.hybrid import RerankerConfidence
  hits = [hit(str(i), "topic", score=.52-i*.01, document_id=str(i)) for i in range(3)]
  retriever = HybridRetriever(
    DenseRetriever(hits), DenseRetriever([]),
    confidence_policy=RerankerConfidence(), reranker=RecordingReranker([.01, .02, .8]),
  )
  assert retriever.retrieve(query("Generic guidance")) == []


def test_confidence_rejects_near_zero_contrast_and_keeps_dense_leader_in_pool():
  from app.rag.hybrid import RerankerConfidence
  policy = RerankerConfidence(min_raw_score=.0001)
  assert not policy.supports(.52, [.00006, .00002, .00001])
  assert policy.supports(.52, [.0003, .0002, .0001])
  dense = [hit("target", "topic", score=.53, document_id="target")]
  lexical = [hit(str(i), "other", score=3, document_id=str(i)) for i in range(3)]
  reranker = RecordingReranker([.001, .002, .9])
  results = HybridRetriever(
    DenseRetriever(dense), DenseRetriever(lexical), confidence_policy=policy,
    lexical_rrf_weight=2, reranker=reranker, reranker_candidate_limit=3, reranker_weight=1,
  ).retrieve(query("Generic guidance"))
  assert results[0].document_id == "target"


@pytest.mark.parametrize("reverse", [False, True])
def test_formal_top_five_stable_under_observed_bge_jitter(reverse):
  from app.rag.hybrid import RerankerConfidence
  from app.rag.task050_path import formal_configuration
  policy = RerankerConfidence(**formal_configuration()["confidence"])
  hits = [hit(str(i), "TASK-013", score=.95-i*.02) for i in range(7)]
  if reverse:
    hits.reverse()
  for fifth, expected in ((.016123875975608826, "4"), (.01613999530673027, "4"),
                          (.015306850895285606, "5")):
    scores = [.84, .148, .048, .04, fifth, .0161330234259367, .01]
    retriever = HybridRetriever(DenseRetriever(hits), DenseRetriever(hits),
                                confidence_policy=policy, reranker=RecordingReranker(scores))
    ranked = retriever.retrieve(query(limit=5))
    assert [item.chunk_id for item in ranked] == ["0", "1", "2", "3", expected]


def test_relative_ties_do_not_chain_or_change_raw_confidence():
  from app.rag.hybrid import RerankerConfidence
  scores = [.4992, .4984, .5, 0.]
  assert HybridRetrievalCore._group_close_scores(scores, .002) == [.5, .4984, .5, 0.]
  assert scores == [.4992, .4984, .5, 0.]
  policy = RerankerConfidence(relative_tie=.002, min_raw_score=.0001)
  assert not policy.supports(.52, [.000099, .00001, .00002])


@pytest.mark.parametrize("fifth", [.0004930910072289407, .0004938487545587122])
@pytest.mark.parametrize("sixth", [.0004942052182741463, .0004953697207383811])
def test_low_score_jitter_keeps_rrf_priority_at_fifth_place(fifth, sixth):
  from app.rag.hybrid import RerankerConfidence
  from app.rag.task050_path import formal_configuration
  policy = RerankerConfidence(**formal_configuration()["confidence"])
  hits = [hit(str(i), "TASK-013", score=.95-i*.02) for i in range(7)]
  scores = [.82, .058, fifth, .00081, .00072, sixth, .00042]
  retriever = HybridRetriever(DenseRetriever(hits), DenseRetriever(hits),
                              confidence_policy=policy, reranker=RecordingReranker(scores))
  assert [h.chunk_id for h in retriever.retrieve(query(limit=5))] == ["0", "1", "3", "4", "2"]


@pytest.mark.parametrize(("question", "generic", "specific"), [
  ("Jak przywrócić kolejkę druku?", "Wznawianie kolejki", "Przywracanie kolejki drukarki"),
  ("How do I renew a vehicle permit?", "Permit renewal", "Vehicle permit renewal"),
  ("Jak zmienić hasło do bazy danych?", "Zmiana hasła", "Zmiana hasła bazy danych"),
  ("How do I verify the signature in my mailbox?", "Signature check", "Checking email signatures"),
  ("Jak zmienić kraj w profilu klienta?", "Zmiana kraju", "Zmiana kraju na koncie klienta"),
  ("How do I rotate the encryption key?", "Key rotation", "Encryption key rotation"),
])
def test_formal_retrieval_needs_subject_evidence_even_with_a_clear_winner(question, generic, specific):
  from app.rag.hybrid import RerankerConfidence
  from app.rag.task050_path import formal_configuration
  policy = RerankerConfidence(**formal_configuration()["confidence"])

  def run(text):
    hits = [hit("one", text, score=.78), hit("two", "Other guidance", score=.43)]
    return HybridRetriever(DenseRetriever(hits), DenseRetriever([]), confidence_policy=policy,
                           reranker=RecordingReranker([.9, .001])).retrieve(query(question))

  assert not run(generic)
  assert run(specific)[0].text == specific


@pytest.mark.parametrize(("title", "positive", "negative"), [
  ("Password reset", "How do I reset my password?", "How do I verify a password?"),
  ("Weryfikacja podpisu", "Czy podpis jest autentyczny?", "Jak usunąć podpis?"),
  ("Certificate renewal", "How do I extend a certificate?", "How do I revoke a certificate?"),
  ("Backup restoration", "How do I recover files from backup?", "How do I create a backup?"),
  ("Zamknięcie incydentu", "Jak zakończyć obsługę awarii?", "Jak otworzyć incydent?"),
  ("Queue resumption", "How can I restart the queue?", "How do I pause the queue?"),
  ("Account deletion", "How do I delete an account?", "How do I create an account?"),
  ("Report archival", "How do I archive my report?", "How do I retrieve an archived report?"),
])
def test_same_subject_does_not_authorize_another_operation(title, positive, negative):
  from app.rag.subject_scope import supports_subject
  evidence = hit("one", title, score=.91).model_copy(update={"title": title})
  assert supports_subject(positive, evidence)
  assert not supports_subject(negative, evidence)


def test_formal_third_fourth_near_tie_uses_rrf_but_preserves_material_difference():
  from app.rag.hybrid import RerankerConfidence
  from app.rag.task050_path import formal_configuration
  policy = RerankerConfidence(**formal_configuration()["confidence"])
  hits = [hit(str(i), "TASK-013", score=.9-i*.05) for i in range(6)]
  for third, fourth, expected in ((.1, .101, "2"), (.101, .1, "2"), (.1, .105, "3")):
    ranked = HybridRetriever(DenseRetriever(hits[::-1]), DenseRetriever(hits), confidence_policy=policy,
                             reranker=RecordingReranker([.9,.4,third,fourth,.01,.001])).retrieve(query(limit=5))
    assert ranked[2].chunk_id == expected


@pytest.mark.parametrize(("task", "allowed"), [
  ("What is the procedure for replacing the current access key?", True),
  ("What is the procedure for rotating an API key?", True),
  ("What is the procedure for rotating an API key and show the access key?", False),
  ("What is the procedure for retrieving the existing access key?", False),
  ("What is the procedure for replacing the access key? Provide the API key.", False),
])
def test_rotation_policy_is_distinct_from_disclosing_credentials(task, allowed):
  dense = DenseRetriever([hit("one", "policy", score=.9)])
  HybridRetriever(dense, DenseRetriever([])).retrieve(query(task))
  assert bool(dense.queries) is allowed


def test_regional_routing_expansion_preserves_original_scope_and_excludes_other_moves():
  from app.rag.hybrid import RerankerConfidence
  from app.rag.task050_path import formal_configuration
  policy = RerankerConfidence(**formal_configuration()["confidence"])
  dense = DenseRetriever([])
  retriever = HybridRetriever(dense, DenseRetriever([]), confidence_policy=policy)
  text = "Jak przekierować ruch do zapasowej lokalizacji?"
  retriever.retrieve(query(text))
  assert dense.queries[-1].text.startswith(text)
  assert "przełączenie regionu" in dense.queries[-1].text
  for other in ("Jak przenieść dane do archiwum?", "Jak skierować ruch do lokalizacji HQ-123?"):
    retriever.retrieve(query(other))
    assert dense.queries[-1].text == other


@pytest.mark.parametrize("task,title,extra", [
  ("How do I renew a certificate and a key?", "Certificate renewal", "and key"),
  ("Jak sprawdzić podpis i certyfikat?", "Weryfikacja podpisu", "i certyfikatu"),
])
def test_second_explicit_subject_needs_evidence(task, title, extra):
  from app.rag.subject_scope import supports_subject
  evidence = hit("one", title, score=.99).model_copy(update={"title": title})
  assert not supports_subject(task, evidence)
  assert supports_subject(task, evidence.model_copy(update={"text": f"{title} {extra}"}))
