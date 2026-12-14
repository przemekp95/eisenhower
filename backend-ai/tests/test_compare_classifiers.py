from unittest import TestCase

from scripts.compare_classifiers import compare_classifiers, grouped_splits
from scripts.benchmark_classifier import conservative_training_group_ids


class CompareClassifiersTest(TestCase):
  def setUp(self):
    self.records = [
      {"text": f"class{label} {language} {i}", "quadrant": label, "language": language}
      for label in range(4) for language in ("en", "pl") for i in range(5)
    ]

  def test_grouped_rotations_keep_translations_together_and_cover_every_row(self):
    groups = conservative_training_group_ids(self.records)
    splits = list(grouped_splits(self.records))
    self.assertEqual(len(splits), 5)
    for fit, stopping, calibration in splits:
      self.assertEqual(sorted(fit + stopping + calibration), list(range(40)))
      self.assertEqual([len(fit), len(stopping), len(calibration)], [24, 8, 8])
      self.assertEqual(sum(len({groups[i] for i in part}) for part in (fit, stopping, calibration)), 20)
    self.assertEqual(sorted(i for _, _, calibration in splits for i in calibration), list(range(40)))

  def test_all_five_models_follow_quadrant_order_and_evaluate_identical_examples(self):
    import torch

    self.addCleanup(torch.set_num_threads, torch.get_num_threads())
    self.addCleanup(torch.set_rng_state, torch.get_rng_state())
    torch.set_num_threads(1)
    examples = [{"text": f"class{i} new", "language": "pl", "quadrant": i} for i in range(4)]
    def encode(texts):
      return [[float(text.startswith(f"class{i}")) for i in range(4)] for text in texts]

    report = compare_classifiers(self.records, examples, encode)
    self.assertEqual(set(report), {
      "tfidf_logistic", "minilm_centroid", "minilm_logistic", "minilm_mlp", "minilm_axes",
    })
    for name, result in report.items():
      self.assertEqual(result["macro_f1"]["runs"], 5, name)
      self.assertEqual(result["macro_f1"]["minimum"], 1.0, name)
      self.assertEqual(result["pl_accuracy"]["mean"], 1.0, name)
      self.assertEqual(result["delegate_recall"]["mean"], 1.0, name)
