"""Opt-in evidence selection after canonical access checks, before generation."""

from collections.abc import Callable
import json
import re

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


def _quoted_codes(text: str, quote: str) -> set[str]:
  # Match boundaries against the original text so a cropped suffix cannot change a code.
  spans = [(m.start(), m.end(), m.group().casefold())
           for m in STRUCTURED_IDENTIFIER.finditer(text[:EXCERPT_LIMIT + 1])
           if m.end() <= EXCERPT_LIMIT]
  codes = set()
  start = text.find(quote, 0, EXCERPT_LIMIT)
  while start >= 0:
    codes.update(code for left, right, code in spans if start <= left and right <= start + len(quote))
    start = text.find(quote, start + 1, EXCERPT_LIMIT)
  return codes


def _procedure_navigation(query: RetrievalQuery) -> tuple[str, str] | None:
  """Only a standalone location query on the search path means document navigation."""
  if not query.search_only:
    return None
  text = " ".join(query.text.split())
  match = STRUCTURED_IDENTIFIER.search(text)
  if not match or text[match.end():] not in ("", "?", "."):
    return None
  prefix = text[:match.start()].casefold()
  code = match.group()
  if prefix in ("where is procedure ", "where is the procedure "):
    return code.casefold(), f"Find procedure {code} itself. A reference to the procedure is insufficient."
  if prefix == "gdzie jest procedura ":
    return code.casefold(), f"Znajdź samą procedurę {code}. Wzmianka o procedurze nie wystarcza."
  return None


def _procedure_source(code: str, hits: list[RetrievalHit]) -> int | None:
  matches = [i for i, hit in enumerate(hits) if code in identifiers(hit.title)]
  if len(matches) != 1:
    return None
  index = matches[0]
  text = hits[index].text.lstrip()
  header = re.match(r"(?:procedure|procedura)\s+", text, re.IGNORECASE)
  record = STRUCTURED_IDENTIFIER.match(text, header.end()) if header else None
  return index if record and record.group().casefold() == code else None


class EvidenceRetriever:
  """Wrap only an ACL-filtered retriever. The reviewer can remove, never supply, hits."""

  def __init__(self, base: Retriever, review: Callable[[str, tuple[str, ...]], str]):
    self.base = base
    self.review = review

  def retrieve(self, query: RetrievalQuery) -> list[RetrievalHit]:
    return self.retrieve_with_context(query)[0]

  def retrieve_with_context(self, query: RetrievalQuery) -> tuple[list[RetrievalHit], dict[str, str]]:
    """Keep request-local text for vetoes only. Never return discarded hits to the generator."""
    hits = [hit.model_copy() for hit in self.base.retrieve(query)]
    return self._select(query, hits), {hit.chunk_id: hit.text for hit in hits}

  def _select(self, query: RetrievalQuery, hits: list[RetrievalHit]) -> list[RetrievalHit]:
    if not hits:
      return []
    if len(hits) > query.limit:
      raise InvalidCandidateSet("Candidate count exceeds requested limit")
    validate_candidates(query, hits)
    navigation = _procedure_navigation(query)
    question = query.text
    if navigation:
      code, question = navigation
      source = _procedure_source(code, hits)
      if source is None:
        return []
    passages = tuple(hit.text for hit in hits)
    try:
      quotes = _verified_quotes(self.review(question, passages), passages)
    except (ValueError, RecursionError, TimeoutError) as error:
      raise RerankerUnavailable("Evidence verification failed") from error
    if navigation and set(quotes) != {source}:
      return []
    required = identifiers(query.text)
    for index, quote in quotes.items():
      if not required:
        break
      required.difference_update(_quoted_codes(passages[index], quote))
    return [] if required else [hit for i, hit in enumerate(hits) if i in quotes]
