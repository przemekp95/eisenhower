"""Whole structured codes shared by retrieval and answer generation."""

from collections.abc import Sequence
import re

from .models import RetrievalHit


STRUCTURED_IDENTIFIER = re.compile(
  r"(?<![\w-])(?=[A-Za-z0-9-]{4,}(?![\w-]))"
  r"(?=[A-Za-z0-9-]*\d)[A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)+(?![\w-])"
)


def identifiers(text: str) -> set[str]:
  return {match.casefold() for match in STRUCTURED_IDENTIFIER.findall(text)}


def supports_identifiers(required: set[str], ranked: Sequence[RetrievalHit]) -> bool:
  missing = required.copy()
  for hit in ranked:
    missing.difference_update(identifiers(hit.title), identifiers(hit.text))
    if not missing:
      return True
  return False
