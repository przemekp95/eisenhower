"""Development only. Never issue a qualification receipt from these comparisons."""
from app.rag import local_evidence
from app.rag.application import RagAnalysisService
from app.rag.hybrid import HybridRetriever, RetrievalConfidencePolicy


def build_reviewed(dense, lexical, reranker, *, fusion="rrf", parallel=False):
  """Use independent canonical readers over the same fixed development snapshot."""
  if reranker is None or (lexical.title_weight, lexical.text_weight) != (10, 1):
    raise ValueError("Reviewed development requires BGE reranking and BM25 weights 10/1")
  return HybridRetriever(
    dense, lexical, fusion_mode=fusion, rrf_k=20,
    dense_rrf_weight=1.0, lexical_rrf_weight=2.0,
    reranker=reranker, reranker_candidate_limit=20, reranker_weight=1.0,
    confidence_policy=RetrievalConfidencePolicy(), parallel_search=parallel,
  )


def reviewed_service(retriever, generator, *, assemble_single=False):
  return RagAnalysisService(
    retriever, generator, None, retrieval_limit=5, score_threshold=0,
    prefer_evidence_titles=True, knowledge_reviewer=local_evidence,
    assemble_single_reviewed=assemble_single,
  )
