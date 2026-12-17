"""Paired retrieval+LLM measurement for the LLM-inclusive qualification.

The retrieval-only golden runner measures one retrieval path. The
LLM-inclusive qualification needs evidence that the *same* retrieval results
feed the answer path, with both stage latencies recorded per case. This
module performs that pairing without re-querying the index between the two
measurements, so the retrieval stage can never silently become a second,
unqualified retrieval path.
"""
from __future__ import annotations

from time import perf_counter
from typing import Callable

from .models import AccessScope, KnowledgeAnswerRequest, RetrievalQuery
from .ports import Retriever


def pair_retrieval_and_answer(
  cases, retriever: Retriever, generator, *, k: int = 5,
  clock: Callable[[], float] = perf_counter,
) -> dict:
  """Retrieve once per case, answer from those hits, record both stages.

  Returns the ``semantic_verifier`` identity plus per-case
  ``retrieval_latencies_ms`` and ``total_latencies_ms`` dictionaries keyed by
  case_id, in the shape ``retrieval_stage_p95`` consumes. Fails closed on
  model-identity drift; provider unavailability propagates so the run aborts
  instead of recording partial evidence.
  """
  if not cases:
    raise ValueError("cases are required for the paired measurement")
  case_ids = [case.case_id for case in cases]
  if len(set(case_ids)) != len(case_ids):
    raise ValueError("cases must be unique")
  retrieval_timings: dict[str, float] = {}
  total_timings: dict[str, float] = {}
  identities: set[tuple[str, str]] = set()
  for case in cases:
    scope = AccessScope(
      tenant_id=case.tenant_id,
      user_id=case.user_id,
      project_ids=case.project_ids,
      roles=case.roles,
    )
    retrieval_started = clock()
    hits = retriever.retrieve(RetrievalQuery(
      text=case.task,
      scope=scope,
      project_id=case.query_project_id,
      limit=k,
    ))
    retrieval_ended = clock()
    retrieval_ms = max(0.0, (retrieval_ended - retrieval_started) * 1000)
    retrieval_timings[case.case_id] = round(retrieval_ms, 6)
    result = generator.answer(KnowledgeAnswerRequest(
      task=case.task,
      context=list(hits),
      language=case.language,
    ))
    total_ended = clock()
    total_ms = max(retrieval_ms, (total_ended - retrieval_started) * 1000)
    total_timings[case.case_id] = round(total_ms, 6)
    identities.add((result.model_id, result.model_revision))
  if len(identities) != 1:
    raise ValueError(
      f"LLM verifier model identity drifted during the paired measurement: "
      f"{sorted(identities)}")
  model_id, model_revision = identities.pop()
  return {
    "semantic_verifier": {"kind": "llm", "model": f"{model_id}@{model_revision}"},
    "retrieval_latencies_ms": retrieval_timings,
    "total_latencies_ms": total_timings,
  }
