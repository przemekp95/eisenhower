"""Prospective retrieval requirements. Do not edit frozen policies in place."""
from copy import deepcopy
from math import ceil, isfinite

from .task050_path import CANDIDATE, formal_configuration


# Review finding M2: the owner's retrieval warm-p95 gate lives in exactly one
# place. Every consumer (qualification and the development review screen) must
# read it from here instead of duplicating the literal.
QUALIFICATION_WARM_P95_MS_MAX = 250.0
# TASK-133: prospective end-to-end gate including retrieval. The target is advisory only.
QUALIFICATION_WITH_LLM_P95_MS_MAX = 8000.0
OPTIMIZATION_WITH_LLM_P95_MS_TARGET = 5000.0


def current_policy(base: dict) -> dict:
  policy = deepcopy(base)
  policy["schema_version"] = "task050-policy-v4"
  policy["global"]["no_answer_accuracy_min"] = .95
  policy["languages"]["complete_hit_min"] = .90
  policy["answers"] = {"coverage_min": .875, "complete_min": .875}
  policy["global"].pop("false_accepts_max", None)
  policy["global"]["false_accept_rate_max"] = .10
  # TASK-134 changes prospective runs only. Keep frozen replay inputs intact.
  if base.get("schema_version", "").startswith("task050-"):
    policy["candidates"] = {CANDIDATE: formal_configuration()}
  policy["latency"].update(
    warm_p95_ms_max=QUALIFICATION_WARM_P95_MS_MAX,
    with_llm_p95_ms_max=QUALIFICATION_WITH_LLM_P95_MS_MAX,
  )
  return policy


def decision_counts(report: dict) -> dict:
  """Count unique cases once, using raw decisions before metric rounding."""
  rows = report["cases"] if "cases" in report else report["repetitions"][0]["cases"]
  if not rows or len({r["case_id"] for r in rows}) != len(rows):
    raise ValueError("Missing or repeated decision evidence")
  for row in rows:
    if (row["language"] not in ("pl", "en")
        or row["actual_no_answer"] is not (not row["retrieved_document_ids"])
        or row["expected_no_answer"] is not (not row["relevant_document_ids"])):
      raise ValueError("Inconsistent retrieval decision")
  negatives = [r for r in rows if r["expected_no_answer"]]
  correct = sum(r["actual_no_answer"] == r["expected_no_answer"] for r in rows)
  counts = {"total": len(rows), "correct": correct, "negative": len(negatives),
            "false_accepts": sum(not r["actual_no_answer"] for r in negatives)}
  for lang in ("pl", "en"):
    positives = [r for r in rows if r["language"] == lang and not r["expected_no_answer"]]
    complete = sum(set(r["relevant_document_ids"]) <= set(r["retrieved_document_ids"]) for r in positives)
    counts[lang] = {"positive": len(positives), "complete": complete}
  return counts


def decision_checks(report: dict, policy: dict) -> dict[str, bool]:
  counts = decision_counts(report)
  checks = {
    "global.no_answer_accuracy_min": (
      counts["correct"] / counts["total"] >= policy["global"]["no_answer_accuracy_min"]),
  }
  if "false_accept_rate_max" in policy["global"]:
    checks["global.false_accept_rate_max"] = (
      counts["negative"] > 0 and counts["false_accepts"] / counts["negative"] <= policy["global"]["false_accept_rate_max"])
  else:
    checks["global.no_false_accepts"] = (
      counts["negative"] > 0 and counts["false_accepts"] <= policy["global"]["false_accepts_max"])
  for lang in ("pl", "en"):
    group = counts[lang]
    checks[f"language_{lang}.complete_hit_min"] = (
      group["positive"] > 0 and group["complete"] / group["positive"] >= policy["languages"]["complete_hit_min"]
    )
  return checks


def retrieval_stage_p95(config: dict, runs: list[dict]) -> float | None:
  """Qualify the extended budget only with paired retrieval and LLM measurements."""
  verifier = config.get("semantic_verifier")
  if verifier is None and not any("retrieval_latencies_ms" in run for run in runs):
    return None
  if (not isinstance(verifier, dict) or verifier.get("kind") != "llm"
      or not isinstance(verifier.get("model"), str) or not verifier["model"].strip()):
    raise ValueError("Missing LLM verifier identity")
  values = []
  for run in runs:
    stage = run.get("retrieval_latencies_ms")
    if not isinstance(stage, dict) or set(stage) != {row["case_id"] for row in run["cases"]}:
      raise ValueError("Missing or extra retrieval timing")
    for row in run["cases"]:
      ms = stage[row["case_id"]]
      if (isinstance(ms, bool) or not isinstance(ms, (int, float))
          or not isfinite(ms) or not 0 < ms <= row["latency_ms"]):
        raise ValueError("Invalid retrieval timing")
      values.append(ms)
  if not values:
    raise ValueError("Empty retrieval timing evidence")
  return sorted(values)[ceil(.95 * len(values)) - 1]
