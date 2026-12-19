"""Scope only already authorized retrieval. Keep excerpt IDs internal to a request."""
from hashlib import sha256
import re

from .answer_evidence import EXCERPT_LIMIT
from .hybrid import HybridRetrievalCore, InvalidCandidateSet, validate_candidates
from .identifiers import STRUCTURED_IDENTIFIER
from .models import RetrievalHit

_EVIDENCE_LIMIT = 20
_PREFIX = re.compile(r"^\[([a-zA-Z0-9-]+)\]\s+")
_BREAK = re.compile(r"\n[ \t]*\n+|\n(?=[-*] |\d+\.(?:[ \t]|$))|(?<=[.!?])\s+(?=[A-ZĄĆĘŁŃÓŚŹŻ])")
_CONTINUATION = re.compile(
  r"(?:unless|except|however|but|only if|provided that|chyba że|jednak|z wyjątkiem|tylko jeśli)\b", re.I)


def separate_scope(question, module_id):
  """Reserve bracketed scope only at the start. Never erase in-body identifiers."""
  match = _PREFIX.match(question)
  if match and STRUCTURED_IDENTIFIER.fullmatch(match[1]):
    if module_id and module_id != match[1]:
      return "", None
    module_id = match[1]
    question = question[match.end():].strip()
    if _PREFIX.match(question):
      return "", None
  if module_id is not None and (len(module_id) > 128 or not STRUCTURED_IDENTIFIER.fullmatch(module_id)):
    return "", None
  return question, module_id


class ExcerptHit(RetrievalHit):
  parent_chunk_id: str
  evidence_rank: int = 0


def _sentences(text):
  start = 0
  for match in _BREAK.finditer(text):
    if _CONTINUATION.match(text, match.end()):
      continue
    segment = text[start:match.start()].strip()
    if _complete_sentence(segment):
      yield segment
    start = match.end()
  last = text[start:].strip()
  if _complete_sentence(last):
    yield last


def _complete_sentence(text):
  return (text.endswith((".", "!", "?")) and not text.startswith("#")
          and not re.fullmatch(r"\d+\.", text))


def _parts(hit):
  if len(hit.text) <= EXCERPT_LIMIT:
    yield hit
    return
  for i, sentence in enumerate(_sentences(hit.text)):
    if len(sentence) <= EXCERPT_LIMIT:
      key = sha256(f"{hit.chunk_id}\0{i}\0{sentence}".encode()).hexdigest()
      yield ExcerptHit(**{**hit.model_dump(), "text": sentence, "chunk_id": key},
                       parent_chunk_id=hit.chunk_id)


class ModuleRetriever:
  """Apply a second scope check before exposing any text to reviewers or generators."""

  def __init__(self, base, *, prefer_titles=False):
    self.prefer_titles = prefer_titles
    self.base = base
    self.parents: dict[str, str] = {}

  def retrieve(self, query):
    raw = self.base.retrieve(query)
    if len(raw) > query.limit:
      raise InvalidCandidateSet("Too many parent chunks")
    hits = [h for h in raw if not query.module_id or h.module_id == query.module_id]
    validate_candidates(query, hits)
    # Request-local veto evidence includes qualifiers outside the selected sentences.
    self.parents = {h.chunk_id: h.text for h in sorted(hits, key=lambda h: h.chunk_id)}
    if not any(len(h.text) > EXCERPT_LIMIT for h in hits):
      return hits
    # Overlapping windows often contain exactly the same sentence. Pick its
    # canonical parent independently of ranking and retain the original score.
    unique = {}
    for hit in sorted(hits, key=lambda h: h.chunk_id):
      for part in _parts(hit):
        unique.setdefault((hit.document_id, hit.content_version, part.text), part)
    terms = set(re.findall(r"\w+", query.text.casefold()))

    def priority(part):
      overlap = len(terms.intersection(re.findall(r"\w+", part.text.casefold())))
      title = len(terms.intersection(re.findall(r"\w+", part.title.casefold()))) if self.prefer_titles else 0
      return -title, -overlap, part.chunk_id

    ranked = sorted(unique.values(), key=priority)
    selected = ranked[:_EVIDENCE_LIMIT]
    # Reordering a covered window changes the evidence seen by the reviewer.
    if self.prefer_titles and len(ranked) > _EVIDENCE_LIMIT:
      represented = {part.document_id for part in selected}
      if any(part.document_id not in represented for part in ranked[_EVIDENCE_LIMIT:]):
        selected = HybridRetrievalCore.diversify_documents(ranked)[:_EVIDENCE_LIMIT]
    for index, part in enumerate(selected):
      if isinstance(part, ExcerptHit):
        part.evidence_rank = index
    return selected
