"""Opt-in evidence selection after canonical access checks, before generation."""

from collections.abc import Callable
import json

from pydantic import BaseModel, ConfigDict, Field

from .answer_evidence import EXCERPT_LIMIT
from .errors import RerankerUnavailable
from .hybrid import InvalidCandidateSet, validate_candidates
from .identifiers import identifiers
from .procedure_lookup import complete_record, procedure_lookup, procedure_navigation, procedure_source, quoted_codes
from .models import RetrievalHit, RetrievalQuery
from .ports import Retriever
from .sequence import boundary, opposite_boundary


class PassageProof(BaseModel):
  model_config = ConfigDict(extra="forbid", strict=True)
  source: int = Field(ge=1, le=20)
  quote: str = Field(min_length=1, max_length=EXCERPT_LIMIT)


class EvidenceDecision(BaseModel):
  model_config = ConfigDict(extra="forbid", strict=True)
  evidence: list[PassageProof] = Field(max_length=20)


def unique_evidence_fields(pairs):
  result = dict(pairs)
  if len(result) != len(pairs):
    raise ValueError("Duplicate decision field")
  return result


def _verified_quotes(raw: str, passages: tuple[str, ...]) -> dict[int, str]:
  if not isinstance(raw, str) or len(raw) > 65536:
    raise ValueError("Invalid evidence envelope")
  decision = EvidenceDecision.model_validate(json.loads(raw, object_pairs_hook=unique_evidence_fields))
  quotes = {}
  for proof in decision.evidence:
    index = proof.source - 1
    if index >= len(passages) or index in quotes:
      raise ValueError("Unknown or repeated source")
    if not proof.quote.strip() or proof.quote not in passages[index][:EXCERPT_LIMIT]:
      raise ValueError("Evidence must be visible in the cited preview")
    quotes[index] = proof.quote
  return quotes


class EvidenceRetriever:
  """Wrap only an ACL-filtered retriever. The reviewer can remove, never supply, hits."""

  def __init__(
    self,
    base: Retriever,
    review: Callable[[str, tuple[str, ...]], str],
    *,
    position_review: Callable[[str, str, str, tuple[str, ...]], bool] | None = None,
    procedure_review: Callable[[str], bool] | None = None,
    joint_evidence: bool = False,
    sufficiency_check: Callable[[str, str, str], bool] | None = None,
  ):
    self.base = base
    self.review = review
    self.procedure_review = procedure_review
    self.position_review = position_review
    self.joint_evidence = joint_evidence
    self.sufficiency_check = sufficiency_check

  def retrieve(self, query: RetrievalQuery) -> list[RetrievalHit]:
    return self.retrieve_with_context(query)[0]

  def retrieve_with_context(self, query: RetrievalQuery) -> tuple[list[RetrievalHit], dict[str, str]]:
    """Keep request-local text for vetoes only. Never return discarded hits to the generator."""
    hits = [hit.model_copy() for hit in self.base.retrieve(query)]
    return self._select(query, hits), {hit.chunk_id: hit.text for hit in hits}

  def _select(self, query: RetrievalQuery, hits: list[RetrievalHit]) -> list[RetrievalHit]:
    if not hits:
      return []
    parents = {getattr(hit, "parent_chunk_id", hit.chunk_id) for hit in hits}
    if len(parents) > query.limit or len(hits) > 20:
      raise InvalidCandidateSet("Candidate count exceeds requested limit")
    validate_candidates(query, hits)
    if self.joint_evidence and not query.search_only:
      located = procedure_lookup(query.text, hits)
      if located is not None:
        return located
    navigation = procedure_navigation(query)
    question = query.text
    if navigation:
      code, question = navigation
      source = procedure_source(code, hits)
      if source is None:
        return []
      if self.procedure_review is not None:
        if not complete_record(code, hits[source]):
          return []
        # A single-record verdict cannot resolve a second passage about the same identifier.
        if any(code in identifiers(hit.text) for i, hit in enumerate(hits) if i != source):
          return []
        return [hits[source]] if self.procedure_review(hits[source].text) is True else []
    passages = tuple(hit.text for hit in hits)
    try:
      quotes = _verified_quotes(self.review(question, passages), passages)
    except (ValueError, RecursionError, TimeoutError) as error:
      raise RerankerUnavailable("Evidence verification failed") from error
    if navigation and set(quotes) != {source}:
      return []
    # Sufficiency check: a quote must answer the question, not merely share its topic.
    if self.sufficiency_check is not None:
      proofs = [(quote, passages[index][:EXCERPT_LIMIT]) for index, quote in quotes.items()]
      if self.joint_evidence and len(proofs) > 1:
        proofs = [("\n".join(quotes.values()), "\n".join(preview for _, preview in proofs))]
      for quote, preview in proofs:
        try:
          sufficient = self.sufficiency_check(question, quote, preview)
        except Exception as error:
          raise RerankerUnavailable("Sufficiency check failed") from error
        if sufficient is not True:
          return []
    # A cropped proof can hide a reversed role. Words alone cannot tell a date from an ordinal.
    if not navigation and boundary(question) != "unspecified":
      for index, quote in quotes.items():
        preview = passages[index][:EXCERPT_LIMIT]
        if opposite_boundary(question, preview) or boundary(preview) == "other":
          if self.position_review is None or self.position_review(question, quote, preview, ()) is not True:
            return []
    required = identifiers(query.text)
    for index, quote in quotes.items():
      if not required:
        break
      required.difference_update(quoted_codes(passages[index], quote))
    return [] if required else [hit for i, hit in enumerate(hits) if i in quotes]
