"""Whole structured codes shared by retrieval and answer generation."""

import re


STRUCTURED_IDENTIFIER = re.compile(
  r"(?<![\w-])(?=[A-Za-z0-9-]{4,}(?![\w-]))"
  r"(?=[A-Za-z0-9-]*\d)[A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)+(?![\w-])"
)


def identifiers(text: str) -> set[str]:
  return {match.casefold() for match in STRUCTURED_IDENTIFIER.findall(text)}
