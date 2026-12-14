from unittest import TestCase

from scripts.compare_classifiers import compare_classifiers, grouped_splits, merge_training
from scripts.benchmark_classifier import conservative_training_group_ids


class CompareClassifiersTest(TestCase):
  def setUp(self):
    import torch

    self.addCleanup(torch.set_num_threads, torch.get_num_threads())
    self.addCleanup(torch.set_rng_state, torch.get_rng_state())
    torch.set_num_threads(1)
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

  def test_default_models_follow_quadrant_order_and_evaluate_identical_examples(self):
    examples = [{"text": f"class{i} new", "language": "pl", "quadrant": i} for i in range(4)]
    def encode(texts):
      return [[float(text.startswith(f"class{i}")) for i in range(4)] for text in texts]

    report = compare_classifiers(self.records, examples, encode)
    self.assertEqual(set(report), {
      "tfidf_logistic", "minilm_centroid", "minilm_logistic", "minilm_mlp", "minilm_axes",
      "minilm_word_char_logistic",
    })
    for name, result in report.items():
      self.assertEqual(result["macro_f1"]["runs"], 5, name)
      self.assertEqual(result["macro_f1"]["minimum"], 1.0, name)
      self.assertEqual(result["pl_accuracy"]["mean"], 1.0, name)
      self.assertEqual(result["delegate_recall"]["mean"], 1.0, name)

  def test_hybrids_learn_lexical_signal_even_when_the_embeddings_are_constant(self):
    examples = [{"text": f"class{i} new", "language": "en", "quadrant": i} for i in range(4)]

    def constant(texts):
      return [[1.0, 0.0] for _ in texts]

    report = compare_classifiers(self.records, examples, constant, bge_encode=constant)
    for name in ("minilm_word_char_logistic", "bge_word_logistic", "bge_char_logistic"):
      self.assertEqual(report[name]["en_accuracy"]["minimum"], 1.0, name)
      self.assertEqual(report[name]["macro_f1"]["runs"], 5, name)

  def test_extra_training_is_additive_and_never_silently_removes_baseline_rows(self):
    extra = {"text": "additional example", "language": "en", "quadrant": 2}
    self.assertEqual(merge_training(self.records, [extra]), self.records + [extra])
    for invalid in (self.records[0], {**self.records[0], "quadrant": 1}, {**extra, "quadrant": 4}):
      with self.subTest(invalid=invalid), self.assertRaises(ValueError):
        merge_training(self.records, [invalid])
