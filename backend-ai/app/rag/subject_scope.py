"""Conservative bilingual subject qualifiers for procedural retrieval.

These are concepts, not prohibited topics. A qualified record can answer a
qualified request. Unknown vocabulary leaves the existing ranker in charge.
"""
import re
import unicodedata
from .procedure_scope import missing_joint_subject, procedure_matches


# Keep distinct objects separate even where operations are synonymous.
_FACETS = tuple(re.compile(r"\b(?:" + pattern + r")\b") for pattern in (
  r"e[ -]?mails?|mail(?:box(?:es)?|s)?|inbox|outlook|poczt\w*|mail\w*|korespondencj\w*",
  r"footer\w*|stopk\w*|stopce",
  r"accounts?|profiles?|kont(?:o|a|u|em|ami|ach)?|koncie|profil\w*",
  r"print(?:er|ers|ing|ed|out|outs)?|wydruk\w*|druk\w*",
  r"passwords?|passphrases?|has(?:lo|la|el|lem|lach|lu)",
  r"encrypt\w*|decrypt\w*|szyfr\w*|zaszyfr\w*",
  r"databases?|sql|baz(?:[aye]|ie)\s+danych",
  r"vehicles?|cars?|automobiles?|pojazd\w*|samochod\w*|auta?",
  r"drawers?|szuflad\w*",
  r"offices?|biur(?:o|a|ze|em|ach|owy\w*)",
  r"badges?|cards?|kart(?:a|y|e|ach|om|ami)|przepustk\w*",
  r"vacation\w*|holidays?|annual leave|time off|urlop\w*",
  r"payments?|platnos\w*|przelew\w*",
  r"invoices?|faktur\w*",
  r"bank(?:ing|s)?|bank\w*",
  r"expenses?|reimburse\w*|wydatk\w*|koszt\w*",
  r"meetings?|spotkan\w*",
  r"telephon\w*|phones?|smartphones?|telefon\w*",
  r"complaints?|reklamacj\w*|skarg\w*",
  r"recordings?|nagran\w*",
  r"contracts?|umow\w*",
  r"licenses?|licences?|licencj\w*",
  r"tickets?|zgloszen\w*|incidents?|incydent\w*",
  r"network\w*|sieci\w*|siec",
  r"domains?|domen\w*",
  r"websites?|witryn\w*",
  r"billing|rozliczen\w*",
  r"shipments?|parcel\w*|przesyl\w*",
  r"orders|purchase order|zamowien\w*",
))


def _normalize(text):
  decomposed = unicodedata.normalize("NFKD", text.casefold().replace("ł", "l"))
  return " ".join("".join(c for c in decomposed if not unicodedata.combining(c)).split())


def supports_subject(question, leader):
  """Do not borrow a missing qualifier from an unrelated lower-ranked hit."""
  query = _normalize(question)
  if not procedure_matches(query, _normalize(leader.title)):
    return False
  evidence = _normalize(f"{leader.title} {leader.text}")
  return _covers_subject(query, evidence)


def citation_covers_subject(question, text):
  """A citation must establish domain qualifiers without metadata or neighbors."""
  return _covers_subject(_normalize(question), _normalize(text))


def _covers_subject(query, evidence):
  required = [pattern for pattern in _FACETS if pattern.search(query)]
  if missing_joint_subject(query, evidence):
    return False
  return all(pattern.search(evidence) for pattern in required)
