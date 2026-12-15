"""Opt-in evidence selection after canonical access checks, before generation."""

from collections.abc import Callable
import json

from pydantic import BaseModel, ConfigDict, Field

from .answer_evidence import EXCERPT_LIMIT
from .errors import RerankerUnavailable
from .hybrid import InvalidCandidateSet, validate_candidates
from .identifiers import STRUCTURED_IDENTIFIER, identifiers
from .models import RetrievalHit, RetrievalQuery
from .ports import Retriever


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


def _verified_positions(raw: str, passages: tuple[str, ...]) -> set[int]:
  if not isinstance(raw, str) or len(raw) > 65536:
    raise ValueError("Invalid evidence envelope")
  decision = EvidenceDecision.model_validate(json.loads(raw, object_pairs_hook=unique_evidence_fields))
  positions = set()
  for proof in decision.evidence:
    index = proof.source - 1
    if index >= len(passages) or index in positions:
      raise ValueError("Unknown or repeated source")
    if not proof.quote.strip() or proof.quote not in passages[index][:EXCERPT_LIMIT]:
      raise ValueError("Evidence must be visible in the cited preview")
    positions.add(index)
  return positions


class EvidenceRetriever:
  """Wrap only an ACL-filtered retriever. The reviewer can remove, never supply, hits."""

  def __init__(self, base: Retriever, review: Callable[[str, tuple[str, ...]], str]):
    self.base = base
    self.review = review

  def retrieve(self, query: RetrievalQuery) -> list[RetrievalHit]:
    hits = [hit.model_copy() for hit in self.base.retrieve(query)]
    if not hits:
      return []
    if len(hits) > query.limit:
      raise InvalidCandidateSet("Candidate count exceeds requested limit")
    validate_candidates(query, hits)
    passages = tuple(hit.text for hit in hits)
    try:
      positions = _verified_positions(self.review(query.text, passages), passages)
    except (ValueError, RecursionError, TimeoutError) as error:
      raise RerankerUnavailable("Evidence verification failed") from error
    selected = [hit for i, hit in enumerate(hits) if i in positions]
    required = identifiers(query.text)
    for hit in selected:
      required.difference_update(
        match.group().casefold() for match in STRUCTURED_IDENTIFIER.finditer(hit.text)
        if match.end() <= EXCERPT_LIMIT
      )
    return [] if required else selected
