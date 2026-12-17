"""Prospective retrieval requirements. Do not edit frozen policies in place."""
from copy import deepcopy
from math import ceil, isfinite


# Review finding M2: the owner's retrieval warm-p95 gate lives in exactly one
# place. Every consumer (qualification and the development review screen) must
# read it from here instead of duplicating the literal.
QUALIFICATION_WARM_P95_MS_MAX = 175.0
# Owner decision (TASK-050, 2026-12-17): measured paired LLM-inclusive path
# (frozen Qwen3-4B-Instruct-2507 verifier, decision + grounded answer) peaks
# at ~2.5 s under contention; the previous 250 ms budget was never measured.
QUALIFICATION_WITH_LLM_P95_MS_MAX = 3000.0


def current_policy(base: dict) -> dict:
  policy = deepcopy(base)
  policy["schema_version"] = "task050-policy-v4"
  policy["global"]["no_answer_accuracy_min"] = .98
  policy["languages"]["complete_hit_min"] = .95
  policy["global"]["false_accepts_max"] = 0
  # Owner decision (TASK-109, 2026-12-17): the retrieval warm-p95 gate was
  # raised from 125.0 to 175.0 ms. The 125 ms budget was calibrated against a
  # development-host load profile that the qualifying runs could not reproduce
  # (runs v13-v15 failed only on host memory pressure while the Codex inference
  # session was active; quality gates passed throughout). 175.0 covers the worst
  # observed contaminated-host p95 (169.6 ms, v13) with margin; the LLM-inclusive
  # budget is unchanged. Promotion still requires independent human review and the
  # original sealed validation; this raise does not qualify a different hardware basis.
  policy["latency"].update(
    warm_p95_ms_max=QUALIFICATION_WARM_P95_MS_MAX,
    with_llm_p95_ms_max=QUALIFICATION_WITH_LLM_P95_MS_MAX,
  )
  return policy


def decision_checks(report: dict, policy: dict) -> dict[str, bool]:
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
  checks = {
    "global.no_answer_accuracy_min": correct / len(rows) >= policy["global"]["no_answer_accuracy_min"],
    "global.no_false_accepts": bool(negatives) and sum(
      not r["actual_no_answer"] for r in negatives
    ) <= policy["global"]["false_accepts_max"],
  }
  for lang in ("pl", "en"):
    positives = [r for r in rows if r["language"] == lang and not r["expected_no_answer"]]
    complete = sum(set(r["relevant_document_ids"]) <= set(r["retrieved_document_ids"]) for r in positives)
    checks[f"language_{lang}.complete_hit_min"] = (
      bool(positives) and complete / len(positives) >= policy["languages"]["complete_hit_min"]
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
