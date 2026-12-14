"""Offline diagnostic on bundled data only. Run python -m scripts.compare_classifiers from backend-ai."""
from collections import defaultdict
from pathlib import Path
import json
import os

from app.config import load_settings
from app.evaluation import (
  aggregate_metric_runs, centroid_logits, fit_temperature, load_evaluation_dataset,
  softmax_rows, stratified_group_kfold_indices,
)
from app.local_model import LocalMiniLMClassifier, clean_training_records, records_fingerprint
from scripts.benchmark_classifier import (
  conservative_training_group_ids, evaluation_sha256, head_logits, metrics_with_slices, train_mlp_head,
)


def grouped_splits(records):
  """Reserve two different folds for early stopping and calibration on each rotation."""
  folds = stratified_group_kfold_indices(
    [row["quadrant"] for row in records], conservative_training_group_ids(records), seed=7,
  )
  if len(folds) != 5:
    raise ValueError("Five independent groups per class are required.")
  for i, (rest, calibration) in enumerate(folds):
    stopping = folds[(i + 1) % len(folds)][1]
    yield sorted(set(rest) - set(stopping)), stopping, calibration


def _scores(texts, vectors, labels, fit, stopping, query_texts, query_vectors, seed):
  import torch
  from sklearn.feature_extraction.text import TfidfVectorizer
  from sklearn.linear_model import LogisticRegression

  x = [vectors[i] for i in fit]
  y = [labels[i] for i in fit]
  tfidf = TfidfVectorizer()
  words = tfidf.fit_transform([texts[i] for i in fit])
  head = train_mlp_head(torch, load_settings({"APP_ENV": "test"}), vectors, labels, fit, stopping, seed=seed)
  urgent = LogisticRegression().fit(x, [label in (0, 1) for label in y]).decision_function(query_vectors)
  important = LogisticRegression().fit(x, [label in (0, 2) for label in y]).decision_function(query_vectors)
  return {
    "tfidf_logistic": LogisticRegression().fit(words, y).decision_function(tfidf.transform(query_texts)).tolist(),
    "minilm_centroid": centroid_logits(x, y, query_vectors),
    "minilm_logistic": LogisticRegression().fit(x, y).decision_function(query_vectors).tolist(),
    "minilm_mlp": head_logits(torch, head, query_vectors),
    # Independent binary log odds yield joint log probabilities up to a shared constant.
    "minilm_axes": [[u + i, u, i, 0.0] for u, i in zip(urgent, important, strict=True)],
  }


def compare_classifiers(records, examples, encode):
  texts = [row["text"] for row in records]
  labels = [row["quadrant"] for row in records]
  vectors = encode(texts)
  test_texts = [row["text"] for row in examples]
  test_vectors = encode(test_texts)
  test_labels = [row["quadrant"] for row in examples]
  languages = [row["language"] for row in examples]
  runs = defaultdict(list)
  for rotation, (fit, stopping, calibration) in enumerate(grouped_splits(records)):
    candidates = _scores(
      texts, vectors, labels, fit, stopping,
      [texts[i] for i in calibration] + test_texts, [vectors[i] for i in calibration] + test_vectors,
      seed=7 + rotation,
    )
    for name, logits in candidates.items():
      n = len(calibration)
      temperature = fit_temperature(logits[:n], [labels[i] for i in calibration])
      metrics = metrics_with_slices(test_labels, softmax_rows(logits[n:], temperature), languages)
      runs[name].append({
        "accuracy": metrics["accuracy"],
        "macro_f1": metrics["macro_f1"],
        "delegate_recall": metrics["per_class"]["1"]["recall"],
        "brier": metrics["calibration"]["brier"],
        **{f"{lang}_accuracy": scores["accuracy"] for lang, scores in metrics["by_language"].items()},
      })
  return {
    name: {key: aggregate_metric_runs([run[key] for run in results]) for key in results[0]}
    for name, results in runs.items()
  }


def main():
  import torch

  torch.set_num_threads(1)
  os.environ["HF_HUB_OFFLINE"] = "1"
  settings = load_settings({"APP_ENV": "test"})
  data = Path(__file__).resolve().parents[1] / "data"
  records = clean_training_records(json.loads((data / "training_data.json").read_text(encoding="utf-8")))
  path = data / "evaluation_v1.json"
  examples = load_evaluation_dataset(path, training_texts=[r["text"] for r in records])["examples"]
  model = LocalMiniLMClassifier(settings=settings)
  print(json.dumps({
    "scope": "Development only. Five grouped rotations reuse the same smoke set. No promotion decision.",
    "encoder": settings.local_model_name,
    "revision": settings.local_model_revision,
    "training_fingerprint": records_fingerprint(records),
    "evaluation_sha256": evaluation_sha256(path),
    "evaluation_examples": len(examples),
    "rotations": [
      {"fit": len(fit), "early_stopping": len(stopping), "calibration": len(calibration)}
      for fit, stopping, calibration in grouped_splits(records)
    ],
    "models": compare_classifiers(records, examples, model._encode),
  }, indent=2))


if __name__ == "__main__":
  main()
