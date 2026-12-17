"""Offline grouped split conformal review for the bilingual classifier."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from app.config import load_settings
from app.evaluation import evaluation_governance_issues, load_evaluation_dataset, normalize_text
from app.local_model import LocalMiniLMClassifier
from scripts.measure_annotation_agreement import sha256 as file_digest


def paired_folds(lines):
  """The four pipe-separated columns hold title and context in Polish, then English."""
  folds = {}
  titles = set()
  for i, line in enumerate(sorted(lines, key=lambda x: sha256(x.encode()).digest())):
    pl, left, en, right = line.split("|")
    for lang, title, context in (("pl", pl, left), ("en", en, right)):
      key = (lang, normalize_text(title))
      if not title.strip() or not context.strip() or key in titles:
        raise ValueError("Missing or repeated title in paired tasks.")
      titles.add(key)
      folds[lang, f"{title}\nContext: {context}"] = i % 2
  return folds


def cutoff(true_probabilities):
  """90% split conformal, using the order statistic of 1 - P(true class)."""
  n = len(true_probabilities)
  if not n:
    raise ValueError("Missing calibration sample.")
  rank = (9 * (n + 1) + 9) // 10
  return sorted(true_probabilities, reverse=True)[rank - 1] if rank <= n else 0


def prediction_set(scores, threshold):
  if (len(scores) != 4 or not all(0 <= p <= 1 for p in scores)
      or abs(sum(scores) - 1) > .00021):  # Four probabilities rounded to four places.
    raise ValueError("Invalid classifier probabilities.")
  return {q for q, p in enumerate(scores) if p >= threshold}


def _summarize(rows):
  sizes = [len(labels) for _, _, labels in rows]
  return {
    "n": len(rows),
    "top1_hits": sum(y == order[0] for y, order, _ in rows),
    "top2_hits": sum(y in order[:2] for y, order, _ in rows),
    "set_hits": sum(y in labels for y, _, labels in rows),
    "set_sizes": [sizes.count(k) for k in range(5)],
    "singleton_hits": sum(labels == {y} for y, _, labels in rows),
    "singleton_urgent_discards": sum(y == 0 and labels == {3} for y, _, labels in rows),
  }


def compare(examples):
  """Evaluate each row once. Fit thresholds on the opposite scenario half only."""
  thresholds = [cutoff([p.probabilities[y] for group, y, p in examples if group != fold])
                for fold in (0, 1)]
  accepted, confirmation = [], []
  for group, y, prediction in examples:
    scores = prediction.probabilities
    labels = prediction_set(scores, thresholds[group])
    # Preserve the served decision even if rounding creates a tie.
    order = sorted(range(4), key=lambda q: (q != prediction.quadrant, -scores[q]))
    target = confirmation if prediction.requires_confirmation else accepted
    target.append((y, order, labels))
  return {
    "min_probability_by_test_fold": thresholds,
    "all": _summarize(accepted + confirmation),
    "accepted": _summarize(accepted),
    "confirmation": _summarize(confirmation),
  }


def benchmark(evaluation, pairs, artifact):
  model = LocalMiniLMClassifier(load_settings({"APP_ENV": "test", "LOCAL_MODEL_ARTIFACT_DIR": str(artifact)}))
  inputs = (evaluation, pairs, model.current_pointer_path)
  digests = list(map(file_digest, inputs))
  model._load_artifacts()
  training = json.loads(model.index_path.read_text())["items"]
  data = load_evaluation_dataset(evaluation, training_texts=[r["text"] for r in training])
  if (data["governance"].get("approval_kind") != "machine-panel-v1"
      or evaluation_governance_issues(data, profile="production")):
    raise ValueError("Expected replayable machine panel.")
  folds = paired_folds(pairs.read_text(encoding="utf-8").splitlines())
  panel = data["governance"]["panel"]["rows"]
  if set(folds) != {(r["language"], r["task"] + "\nContext: " + r["context"]) for r in panel}:
    raise ValueError("Translation pairs do not match panel.")
  result = dict(production_eligible=False, target=.9, pairs=len(folds)//2,
                evaluation_sha256=digests[0], pairs_sha256=digests[1], pointer_sha256=digests[2])
  examples = data["examples"]
  for mode in ("title", "context"):
    texts = [row["text"] for row in examples]
    if mode == "title":
      texts = [t.split("\nContext: ", 1)[0] for t in texts]
    predictions = []
    for i in range(0, len(texts), 16):
      predictions.extend(model.predict_many(texts[i:i+16], limit=0))
    result[mode] = {
      lang: compare([(folds[lang, row["text"]], row["quadrant"], p)
                     for row, p in zip(examples, predictions, strict=True) if row["language"] == lang])
      for lang in ("pl", "en")
    }
  if list(map(file_digest, inputs)) != digests:
    raise ValueError("Review inputs changed during scoring.")
  return result


if __name__ == "__main__":
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("evaluation", type=Path)
  parser.add_argument("pairs", type=Path, help="One PL title|PL context|EN title|EN context per line")
  parser.add_argument("artifact", type=Path)
  args = parser.parse_args()
  print(json.dumps(benchmark(args.evaluation, args.pairs, args.artifact), indent=2))
