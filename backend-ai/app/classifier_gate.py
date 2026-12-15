"""Apply the same quality policy during training and production admission."""
from typing import Any
import math

from .config import Settings
from .evaluation import assess_promotion, decision_threshold, panel_threshold


def _decision_counts(metrics, size):
  """Recover discrete decisions from the six-decimal selective report."""
  accepted = metrics.get("accepted_count")
  rejected = metrics.get("rejected_count")
  accuracy = metrics.get("accepted_accuracy")
  counts = (size, accepted, rejected, metrics.get("accepted_urgent_discards"))
  if any(isinstance(n, bool) or not isinstance(n, int) for n in counts):
    return None
  if accepted <= 0 or rejected < 0 or accepted + rejected != size:
    return None
  if (any(type(metrics.get(key)) not in (int, float)
          for key in ("coverage", "confirmation_rate", "accepted_accuracy"))
      or metrics["coverage"] != round(accepted / size, 6)
      or metrics["confirmation_rate"] != round(rejected / size, 6)
      or not 0 <= accuracy <= 1):
    return None
  correct = round(accuracy * accepted)
  return (accepted, correct) if round(correct / accepted, 6) == accuracy else None


def _panel_counts_match(report):
  """Titles and context share examples. Only the context feeds the overall score."""
  candidate = report["candidate"]
  slices = report["panel_slices"]
  total = accepted = correct = 0
  for lang in ("pl", "en"):
    size = candidate["by_language"].get(lang, {}).get("sample_count")
    context = _decision_counts(slices[f"context.{lang}"], size)
    if context is None or _decision_counts(slices[f"title.{lang}"], size) is None:
      return False
    total += size
    accepted += context[0]
    correct += context[1]
  return (total == candidate["sample_count"]
          and _decision_counts(report["selective"], total) == (accepted, correct))


def panel_slices_pass(settings, slices):
  """A short title may abstain more often. Accepted suggestions must stay reliable."""
  if not isinstance(slices, dict):
    return False
  for mode in ("title", "context"):
    for lang in ("pl", "en"):
      metrics = slices.get(f"{mode}.{lang}", {})
      if not isinstance(metrics, dict):
        return False
      accuracy = metrics.get("accepted_accuracy")
      threshold = panel_threshold(settings.local_model_confidence_threshold, title=mode == "title")
      if (type(accuracy) not in (int, float)
          or not settings.local_model_minimum_selective_accuracy <= accuracy <= 1
          or metrics.get("accepted_urgent_discards") != 0):
        return False
      coverage = metrics.get("coverage")
      if type(coverage) not in (int, float) or not 0 < coverage <= 1:
        return False
      if (metrics.get("threshold") != threshold
          or metrics.get("discard_threshold") != decision_threshold(3, threshold)
          or (mode == "context" and coverage < settings.local_model_minimum_automatic_coverage)):
        return False
  return True


def classifier_gate(settings: Settings, report: dict[str, Any]) -> dict[str, Any]:
  candidate_metrics = report["candidate"]
  baseline_metrics = report["centroid_baseline"]
  incumbent_metrics = report["incumbent"]
  governance_issues = report["governance_issues"]
  evaluation_sha256 = report["evaluation_sha256"]
  leakage = report["semantic_leakage"]
  by_language = candidate_metrics["by_language"]
  selective_metrics = report["selective"]
  gate = assess_promotion(
    candidate_metrics,
    baseline_metrics=baseline_metrics,
    incumbent_metrics=incumbent_metrics,
    minimum_macro_f1=settings.local_model_minimum_macro_f1,
    maximum_ece=settings.local_model_maximum_ece,
    maximum_nll=settings.local_model_maximum_nll,
    maximum_brier=settings.local_model_maximum_brier,
    minimum_per_class_f1=settings.local_model_minimum_per_class_f1,
    allowed_regression=settings.local_model_allowed_regression,
  )
  gate_reasons = gate["reasons"]
  gate_reasons.extend(governance_issues)
  if "panel_slices" in report and (
      not panel_slices_pass(settings, report["panel_slices"]) or not _panel_counts_match(report)
  ):
    gate_reasons.append({"code": "weak_machine_panel_slice"})
  approved_sha256 = settings.local_model_approved_evaluation_sha256
  if settings.local_model_evaluation_profile == "production":
    if approved_sha256 is None:
      gate_reasons.append({"code": "approved_evaluation_sha256_missing"})
    elif evaluation_sha256 != approved_sha256:
      gate_reasons.append(
        {"code": "approved_evaluation_sha256_mismatch", "actual": evaluation_sha256, "required": approved_sha256}
      )
  if leakage["pairs_above_threshold"] > settings.local_model_maximum_semantic_leaks:
    gate_reasons.append(
      {
        "code": "semantic_evaluation_leakage",
        "actual": leakage["pairs_above_threshold"],
        "maximum": settings.local_model_maximum_semantic_leaks,
      }
    )
  weak_languages = {
    language: metrics["macro_f1"]
    for language, metrics in by_language.items()
    if float(metrics["macro_f1"]) < settings.local_model_minimum_language_macro_f1
  }
  if weak_languages:
    gate_reasons.append(
      {
        "code": "language_macro_f1_too_low",
        "actual": weak_languages,
        "minimum": settings.local_model_minimum_language_macro_f1,
      }
    )
  if selective_metrics.get("accepted_urgent_discards") != 0:
    gate_reasons.append({"code": "unsafe_urgent_discard"})
  if selective_metrics["coverage"] < settings.local_model_minimum_automatic_coverage:
    gate_reasons.append(
      {
        "code": "automatic_coverage_too_low",
        "actual": selective_metrics["coverage"],
        "minimum": settings.local_model_minimum_automatic_coverage,
      }
    )
  accepted_accuracy = selective_metrics["accepted_accuracy"]
  if accepted_accuracy is None or accepted_accuracy < settings.local_model_minimum_selective_accuracy:
    gate_reasons.append(
      {
        "code": "selective_accuracy_too_low",
        "actual": accepted_accuracy,
        "minimum": settings.local_model_minimum_selective_accuracy,
      }
    )
  gate["passed"] = not gate_reasons
  return gate


def production_metrics_pass(settings: Settings, report: dict[str, Any], count: int, *, language_counts=None) -> bool:
  """A stored pass may have been issued under different operating thresholds."""
  try:
    candidate = report["candidate"]
    selective = report["selective"]
    leakage = report["semantic_leakage"]
    calibration = candidate["calibration"]
    pairs = leakage["pairs_above_threshold"]
    if isinstance(pairs, bool) or not isinstance(pairs, int) or pairs < 0:
      return False
    if (candidate["sample_count"] != count
        or set(candidate["per_class"]) != {"0", "1", "2", "3"}
        or not {"pl", "en"}.issubset(candidate["by_language"])):
      return False
    if "panel_slices" in report and language_counts is not None:
      if {lang: data["sample_count"] for lang, data in candidate["by_language"].items()} != language_counts:
        return False
    if (selective["threshold"] != settings.local_model_confidence_threshold
        or selective["discard_threshold"] != decision_threshold(3, settings.local_model_confidence_threshold)
        or leakage["threshold"] != settings.local_model_semantic_leakage_threshold):
      return False
    rates = [
      candidate["macro_f1"], report["centroid_baseline"]["macro_f1"],
      selective["coverage"], selective["accepted_accuracy"], calibration["ece"],
      *(row["f1"] for row in candidate["per_class"].values()),
      *(row["macro_f1"] for row in candidate["by_language"].values()),
    ]
    if report["incumbent"] is not None:
      rates.append(report["incumbent"]["macro_f1"])
    if not all(type(rate) in (float, int) and 0 <= rate <= 1 for rate in rates):
      return False
    if not all(math.isfinite(value) and value >= 0 for value in (calibration["nll"], calibration["brier"])):
      return False
    return classifier_gate(settings, report)["passed"]
  except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
    return False
