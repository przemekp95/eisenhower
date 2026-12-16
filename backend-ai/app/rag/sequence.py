"""Conservative veto for explicit opposing positions in knowledge evidence."""

import re
from typing import Literal

Position = Literal["opening", "closing", "other", "unspecified"]

_OPEN = re.compile(
  r"\b(?:first|earliest|opening|opened|opens|begins?|began|beginning|started|starts|"
  r"pierwsz\w*|początek|początk\w*|rozpocz\w*|otwier\w*|otwarci\w*)\b", re.IGNORECASE,
)
_CLOSE = re.compile(
  r"\b(?:last|closing|closed|closes|ended|ends|ending|"
  r"ostatni\w*|koniec|końcu|kończ\w*|zakończ\w*|zamyk\w*|zamknięci\w*)\b", re.IGNORECASE,
)


def boundary(text: str) -> Position:
  opening, closing = _OPEN.search(text), _CLOSE.search(text)
  if opening and closing:
    return "other"
  if opening:
    return "opening"
  return "closing" if closing else "unspecified"


def opposite_boundary(question: str, text: str) -> bool:
  return (boundary(question), boundary(text)) in {("opening", "closing"), ("closing", "opening")}
