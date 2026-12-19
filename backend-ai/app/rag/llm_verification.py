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

from .answer_audit import answer_record
from .errors import InvalidGenerationOutput
from .models import AccessScope, KnowledgeAnswerRequest, RetrievalQuery
from .ports import Retriever
from .task050_path import DIRECT


def apply_paired_evidence(report: dict, paired: dict) -> dict:
  """Bind paired evidence onto a golden-run report as one evidence source.

  The paired phase re-measures retrieval under LLM load, so its per-case
  retrieval time can exceed the retrieval-only golden-run ``latency_ms``.
  retrieval_stage_p95 requires ``0 < retrieval <= row latency``; binding each
  row's latency to the paired total keeps both stage budgets on identical,
  self-consistent evidence instead of two contradictory measurements.
  """
  report.update(paired)
  for row in report["cases"]:
    row["latency_ms"] = paired["total_latencies_ms"][row["case_id"]]
  return report


def _audit_orders(case, hits, result, generator):
  entry = answer_record(case, hits, result)
  if len(entry["visible"]) < 2:
    return entry
  # The renderer sorts by score then chunk ID. Reverse only what it showed,
  # preserving the original retrieval evidence and untouched production scores.
  by_id = {hit.chunk_id: hit for hit in hits}
  context = [by_id[key].model_copy(update={"score": 1 / rank})
             for rank, key in enumerate(reversed(entry["visible"]), 1)]
  start = perf_counter()
  reverse = generator.answer(KnowledgeAnswerRequest(
    task=case.task, context=context, language=case.language))
  entry["reverse_ms"] = (perf_counter() - start) * 1000
  if (reverse.model_id, reverse.model_revision) != (result.model_id, result.model_revision):
    raise ValueError("Source reversal changed model identity")
  entry["reverse"] = answer_record(case, hits, reverse)
  return entry


def pair_retrieval_and_answer(
  cases, retriever: Retriever, generator, *, k: int = 5,
  clock: Callable[[], float] = perf_counter, audit_answers: bool = False,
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
  audit = {}
  degenerate: list[tuple[str, dict]] = []
  reverse_failures = []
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
    try:
      result = generator.answer(KnowledgeAnswerRequest(
        task=case.task,
        context=list(hits),
        language=case.language,
      ))
    except InvalidGenerationOutput as error:
      # A degenerate generation (e.g. truncated JSON under a frozen seed) is
      # deterministic, so retrying cannot help; the phase must still measure
      # every remaining case and then fail closed with the full list, not the
      # first one, so a 20-minute run stays triageable.
      detail = getattr(error, "detail", None)
      degenerate.append((case.case_id, detail if isinstance(detail, dict) else {}))
      continue
    total_ended = clock()
    total_ms = max(retrieval_ms, (total_ended - retrieval_started) * 1000)
    total_timings[case.case_id] = round(total_ms, 6)
    if audit_answers:
      try:
        audit[case.case_id] = _audit_orders(case, hits, result, generator)
      except InvalidGenerationOutput as error:
        reverse_failures.append(case.case_id)
        degenerate.append((case.case_id, error.detail if isinstance(error.detail, dict) else {}))
        continue
    identities.add((result.model_id, result.model_revision))
  if degenerate:
    error = InvalidGenerationOutput(
      "degenerate generation output in paired qualification: "
      + ", ".join(case_id for case_id, _ in degenerate))
    first = degenerate[0][1]
    error.detail = {
      "reason": "degenerate_generation",
      "case_ids": [case_id for case_id, _ in degenerate],
      "reverse_case_ids": reverse_failures,
      "attempts": len(cases),
      "retrieval_latencies_ms": retrieval_timings,
      "total_latencies_ms": total_timings,
      **{key: first[key] for key in ("stage", "finish_reason") if key in first},
    }
    raise error
  if len(identities) != 1:
    raise ValueError(
      f"LLM verifier model identity drifted during the paired measurement: "
      f"{sorted(identities)}")
  model_id, model_revision = identities.pop()
  return {
    **({"answer_audit": audit, "answer_path": DIRECT} if audit_answers else {}),
    "semantic_verifier": {"kind": "llm", "model": f"{model_id}@{model_revision}"},
    "retrieval_latencies_ms": retrieval_timings,
    "total_latencies_ms": total_timings,
  }
