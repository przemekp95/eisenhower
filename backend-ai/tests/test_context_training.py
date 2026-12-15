"""Contract for the offline bilingual, synthetic training supplement."""
import json
from collections import Counter, defaultdict
from pathlib import Path

from app.evaluation import load_evaluation_dataset
from app.local_model import clean_training_records


def test_context_training_is_balanced_paired_and_separate_from_evaluation():
  root = Path(__file__).resolve().parents[1]
  rows = json.loads((root / "benchmarks/context_training.json").read_text(encoding="utf-8"))
  original = clean_training_records(json.loads((root / "data/training_data.json").read_text(encoding="utf-8")))
  assert Counter((row["quadrant"], row["language"]) for row in rows) == {
    (label, language): 5 for label in range(4) for language in ("en", "pl")
  }
  groups = defaultdict(list)
  for row in rows:
    assert row["source"] == "synthetic"
    title, context = row["text"].split("\nContext: ")
    assert title and context and len(row["text"]) <= 500
    groups[row["semantic_group_id"]].append(row)
  for group in groups.values():
    assert sorted(row["language"] for row in group) == ["en", "pl"]
    assert len({row["quadrant"] for row in group}) == 1
  assert len(clean_training_records(original + rows)) == len(original + rows)
  load_evaluation_dataset(root / "data/evaluation_v1.json", training_texts=[r["text"] for r in rows])
