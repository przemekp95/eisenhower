"""Exact procedure navigation over already authorized records."""

import re

from .answer_evidence import EXCERPT_LIMIT
from .identifiers import STRUCTURED_IDENTIFIER, identifiers
from .models import RetrievalHit, RetrievalQuery


def quoted_codes(text: str, quote: str) -> set[str]:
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


def procedure_navigation(query: RetrievalQuery) -> tuple[str, str] | None:
  """Only a standalone location query on the search path means document navigation."""
  if not query.search_only:
    return None
  return _navigation_intent(query.text)


def _navigation_intent(task: str, *, commands=False) -> tuple[str, str] | None:
  text = " ".join(task.split())
  match = STRUCTURED_IDENTIFIER.search(text)
  if not match or text[match.end():] not in ("", "?", "."):
    return None
  prefix = text[:match.start()].casefold()
  code = match.group()
  if commands and prefix in ("find procedure ", "find the procedure ", "show procedure ",
                             "show the procedure ", "pokaż procedurę ", "znajdź procedurę "):
    return code.casefold(), text
  if prefix in ("where is procedure ", "where is the procedure "):
    return code.casefold(), f"Find procedure {code} itself. A reference to the procedure is insufficient."
  if prefix == "gdzie jest procedura ":
    return code.casefold(), f"Znajdź samą procedurę {code}. Wzmianka o procedurze nie wystarcza."
  return None


def procedure_source(code: str, hits: list[RetrievalHit]) -> int | None:
  matches = [i for i, hit in enumerate(hits) if code in identifiers(hit.title)]
  if len(matches) != 1:
    return None
  index = matches[0]
  text = hits[index].text.lstrip()
  header = re.match(r"(?:procedure|procedura)\s+", text, re.IGNORECASE)
  record = STRUCTURED_IDENTIFIER.match(text, header.end()) if header else None
  return index if record and record.group().casefold() == code else None


# Match only a status directly attached to the record header. Future actions inside a rule are valid.
_PROPOSED_RECORD = re.compile(
  r"^[\s:.,–—()\[\]-]*(?:będzie|ma\s+(?:zostać|powstać)|projekt|wersja\s+robocza|"
  r"will|draft|proposed|is\s+(?:planned|scheduled|proposed|a\s+draft))\b",
  re.IGNORECASE,
)


_INACTIVE_TITLE = re.compile(
  r"\b(?:withdrawn|rescinded|revoked|obsolete|draft|proposed|wycofana|uchylona|nieobowiązująca|"
  r"projekt\s+procedury|wersja\s+robocza)\b",
  re.IGNORECASE,
)
_NEXT_HEADING = re.compile(r"(?:^|[\n.:;!?—–])\s*(?:procedure|procedura)\s+", re.IGNORECASE)


def complete_record(code: str, hit: RetrievalHit) -> bool:
  """Require the full candidate in the displayed proof so clipping cannot hide a withdrawal."""
  text = hit.text
  if _INACTIVE_TITLE.search(STRUCTURED_IDENTIFIER.sub(" ", hit.title)):
    return False
  if len(text) > EXCERPT_LIMIT or code not in quoted_codes(text, text):
    return False
  header = STRUCTURED_IDENTIFIER.search(text)
  if header is None:
    return False
  body = text[header.end():]
  if any(STRUCTURED_IDENTIFIER.match(body, m.end()) for m in _NEXT_HEADING.finditer(body)):
    return False
  return any(c.isalpha() for c in body) and not _PROPOSED_RECORD.match(body)


_SCOPE_STATEMENT = re.compile(
  r"\s+(?:describes|covers|defines|regulates|opisuje|obejmuje|określa|reguluje)"
  r"\s+[^.!?;\n]+[.]?", re.IGNORECASE,
)


_RECORD_REQUEST = re.compile(
  r"(?:(?:find|show|znajdź|pokaż) (?:(?:the )?(?:record|rekord|document|dokument) )?)?"
  r"(?P<code>[^ .?]+)[.?]?", re.IGNORECASE,
)
_RECORD_HEADER = re.compile(r"(?:(?:record|rekord|document|dokument)\s+)?", re.IGNORECASE)


def _record_lookup(task, hits):
  match = _RECORD_REQUEST.fullmatch(" ".join(task.split()))
  if not match or not STRUCTURED_IDENTIFIER.fullmatch(match["code"]):
    return None
  code = match["code"].casefold()
  candidates = [h for h in hits if code in identifiers(h.title) | identifiers(h.text)]
  if len(candidates) != 1:
    return []
  hit = candidates[0]
  if code not in identifiers(hit.title) or not complete_record(code, hit) or _INACTIVE_TITLE.search(hit.text):
    return []
  text = hit.text.strip()
  header = STRUCTURED_IDENTIFIER.match(text, _RECORD_HEADER.match(text).end())
  if header and header.group().casefold() == code and re.fullmatch(
      r"\s*[:–—]\s*[^.!?;\n]+[.]?", text[header.end():]):
    return [hit]
  if procedure_source(code, candidates) == 0 and _has_scope(hit):
    return [hit]
  return []


def _has_scope(hit):
  header = STRUCTURED_IDENTIFIER.search(hit.text)
  return header and _SCOPE_STATEMENT.fullmatch(hit.text[header.end():].rstrip())


def procedure_lookup(task: str, hits: list[RetrievalHit]) -> list[RetrievalHit] | None:
  """None means a factual request. An unresolved lookup must never become a guess."""
  intent = _navigation_intent(task, commands=True)
  if intent is None:
    return _record_lookup(task, hits)
  code = intent[0]
  index = procedure_source(code, hits)
  if index is None or any(code in identifiers(h.text) for i, h in enumerate(hits) if i != index):
    return []
  hit = hits[index]
  if not complete_record(code, hit) or _INACTIVE_TITLE.search(hit.text):
    return []
  if not _has_scope(hit):
    return []
  return [hit]
