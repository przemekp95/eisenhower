"""Model-independent checks for labelled scalar evidence, without rewriting citations."""
from string import punctuation


def _assignment(text):
  """Return None for prose. A scalar assignment cannot carry a second payload."""
  owner, colon, body = text.strip().partition(":")
  if not colon or not owner.replace("-", "").isalnum() or not ("-" in owner or any(c.isdigit() for c in owner)):
    return None
  for separator in (" — ", " – ", " - "):
    label, delimiter, value = body.strip().partition(separator)
    if delimiter:
      scalar = value.strip().removesuffix(".")
      if not scalar.replace("-", "").replace("_", "").isalnum():
        raise ValueError("Ambiguous scalar")
      return owner.casefold(), " ".join(label.casefold().split()), scalar
  return None


def inconsistent_records(context):
  """Compare before selection so omitted contradictory records remain visible."""
  seen = {}
  for hit in context:
    try:
      entry = _assignment(hit.text)
    except ValueError:
      return True
    if entry:
      owner, field, value = entry
      if seen.setdefault((owner, field), value) != value:
        return True
  return False


def fields_supported(task, records):
  """Require the full field name of each structured citation in the question."""
  question = " " + " ".join(word.strip(punctuation) for word in task.casefold().split()) + " "
  for text in records:
    entry = _assignment(text)
    if entry and f" {entry[1]} " not in question:
      return False
  return True
