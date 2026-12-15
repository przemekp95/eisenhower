"""Select bounded, verbatim previews. A literal match does not prove entailment."""

import re

from .identifiers import STRUCTURED_IDENTIFIER

EXCERPT_LIMIT = 280


def answer_excerpt(text: str, answer: str, required: set[str]) -> str | None:
  """Keep complete query codes and any literal answer together in the visible citation."""
  # Match against the original text. Cropping OPS-120 must never create a match for OPS-12.
  spans = [
    (match.end(), match.start(), match.group().casefold())
    for match in STRUCTURED_IDENTIFIER.finditer(text)
    if match.group().casefold() in required
  ]
  literal = answer.strip()
  answers = [
    (match.end(), match.start(), "") for match in re.finditer(
      r"(?<!\w)" + re.escape(literal) + r"(?!\w)", text, flags=re.IGNORECASE,
    )
  ] if literal else []
  if not required and not answers:
    # Paraphrases without a literal anchor retain the original preview.
    return text[:EXCERPT_LIMIT]

  # The empty key denotes the literal answer. Keep the latest start of each anchor.
  latest: dict[str, int] = {}
  needed = len(required) + bool(answers)
  for end, start, anchor in sorted(spans + answers):
    latest[anchor] = start
    if len(latest) != needed:
      continue
    first = min(latest.values())
    if end - first <= EXCERPT_LIMIT:
      # Preserve surrounding qualifiers and avoid cutting short passages.
      offset = max(0, min((first + end - EXCERPT_LIMIT) // 2, len(text) - EXCERPT_LIMIT))
      return text[offset:offset + EXCERPT_LIMIT]
  return None
