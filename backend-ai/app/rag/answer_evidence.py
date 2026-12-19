"""Select bounded, verbatim previews. A literal match does not prove entailment."""

import re

from ..generation.models import KNOWLEDGE_CLAIM_MAX_LENGTH
from .identifiers import STRUCTURED_IDENTIFIER

EXCERPT_LIMIT = 280
# Consume a structured code before considering any of its digits as standalone values.
_VALUE_TOKEN = re.compile(
  rf"{STRUCTURED_IDENTIFIER.pattern}|[+−-]?\d+(?:[.,]\d+)*\w*|\w+"
)


def _values(text: str):
  for match in _VALUE_TOKEN.finditer(text):
    if any(char.isdecimal() for char in match.group()):
      yield match.end(), match.start(), match.group().casefold()


def answer_excerpt(text: str, answer: str, required: set[str]) -> str | None:
  """Bind query codes and generated values to one unmodified source window."""
  required = required.union(value for _, _, value in _values(answer))
  spans = [span for span in _values(text) if span[2] in required] if required else []
  literal = answer.strip()
  answers = [
    (match.end(), match.start(), "") for match in re.finditer(
      r"(?<!\w)(?<!\d[.,])" + re.escape(literal) + r"(?!\w|[.,]\d)",
      text, flags=re.IGNORECASE,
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


def exact_claims(output, sources: dict[str, str], *, limit=KNOWLEDGE_CLAIM_MAX_LENGTH) -> bool:
  """For extractive records, check each binding and the complete displayed text."""
  if output.status == "insufficient_evidence":
    return output.answer is None and not output.claims and not output.citations
  return (
    bool(output.claims)
    and len(output.claims) == len(output.citations)
    and output.answer == "\n".join(claim.statement for claim in output.claims)
    and all(claim.citation_ids == [key] and claim.statement == sources.get(key)
            and bool(claim.statement.strip()) and len(claim.statement) <= limit
            for claim, key in zip(output.claims, output.citations, strict=True))
  )
