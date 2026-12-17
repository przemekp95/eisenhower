"""Accepted retrieval requirements on raw, bilingual evidence."""
import json

import pytest

from app.rag.task049_evaluation import _absolute_checks, aggregate_repeated_reports
from scripts import run_task050_qualification as cli
from test_retrieval_task049_gate import report
from test_task050_qualification import legacy_packet, packet, measured_report


def measured():
  return measured_report()


def policy():
  return cli.current_policy(json.loads((cli.POLICIES / "policy-v2.json").read_bytes()))


def test_v4_boundaries_use_raw_decisions_and_complete_results_per_language():
  candidate = measured()
  assert all(_absolute_checks(candidate, policy()).values())
  pooled = aggregate_repeated_reports([candidate] * 5)
  assert all(_absolute_checks(pooled, policy()).values())
  candidate["cases"][1]["retrieved_document_ids"] = ["a"]
  checks = _absolute_checks(candidate, policy())
  assert not checks["language_pl.complete_hit_min"]
  assert checks["language_en.complete_hit_min"] and checks["global.no_answer_accuracy_min"]


def test_one_unjustified_hit_blocks_even_at_99_percent_accuracy():
  candidate = measured()
  for i in (0, 50):
    candidate["cases"][i].update(actual_no_answer=False, retrieved_document_ids=["a", "b"])
  candidate["cases"][-1].update(actual_no_answer=False, retrieved_document_ids=["wrong"])
  candidate["metrics"]["no_answer_accuracy"] = .99
  checks = _absolute_checks(candidate, policy())
  assert checks["global.no_answer_accuracy_min"] and not checks["global.no_false_accepts"]


def test_rounded_accuracy_cannot_hide_a_miss():
  candidate = measured()
  candidate["cases"].pop()
  assert not _absolute_checks(candidate, policy())["global.no_answer_accuracy_min"]


def test_v4_fresh_policy_binds_thresholds_and_dataset(tmp_path):
  seed, _, questions, v3 = legacy_packet(tmp_path)
  v4 = cli.current_policy(v3)
  assert v4["schema_version"] == "task050-policy-v4"
  assert {x.dataset_version for x in cli.qualification_dataset(seed, v4, questions).cases} == {
    "task050-qualification-v4"}
  assert v3["global"]["no_answer_accuracy_min"] == 1
  v4["languages"]["complete_hit_min"] = .94
  with pytest.raises(ValueError):
    cli.check_policy(v4, replay=False)


def test_unverified_scalar_cannot_unlock_llm_budget():
  trial = measured()
  trial["retrieval_p95_ms"] = 35
  trial["metrics"]["latency_ms"]["p95"] = 188
  assert not _absolute_checks(trial, policy())["latency.warm_p95_ms_max"]


def test_owner_reraised_retrieval_budget_and_rejects_only_above_it():
  # Owner decision (TASK-109): the 125 ms retrieval gate was calibrated on a
  # development host whose load profile no longer represents the qualifying
  # basis; it is raised to 175 ms.
  assert policy()["latency"]["warm_p95_ms_max"] == 175.0
  # Owner decision (TASK-050, 2026-12-17): the 250 ms LLM-inclusive budget was
  # never measured; a paired measurement of the frozen verifier path
  # (Qwen3-4B-Instruct-2507, decision + grounded answer, ~25 tok/s under
  # contention) shows a p95 of ~2.5 s. The owner raised the budget to 3000 ms
  # based on that measurement.
  assert policy()["latency"]["with_llm_p95_ms_max"] == 3000.0
  trial = measured()
  trial["metrics"]["latency_ms"]["p95"] = 175.0
  assert _absolute_checks(trial, policy())["latency.warm_p95_ms_max"]
  trial["metrics"]["latency_ms"]["p95"] = 175.01
  assert not _absolute_checks(trial, policy())["latency.warm_p95_ms_max"]
