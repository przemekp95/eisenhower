"""Accepted retrieval requirements on raw, bilingual evidence."""
import json

import pytest

from app.rag.task049_evaluation import _absolute_checks, aggregate_repeated_reports
from scripts import run_task050_qualification as cli
from test_retrieval_task049_gate import report
from test_task050_qualification import packet


def measured():
  result = report(no_answer=.98, p95=125)
  result["dataset_version"] = "v4-test"
  result["cases"] = [
    dict(case_id=f"{lang}-{i}", language=lang, expected_no_answer=i >= 20,
         actual_no_answer=i >= 20 or i == 0, relevant_document_ids=[] if i >= 20 else ["a", "b"],
         retrieved_document_ids=[] if i >= 20 or i == 0 else ["a", "b"], latency_ms=125)
    for lang in ("pl", "en") for i in range(50)
  ]
  return result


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
  seed, _, questions, v3 = packet(tmp_path)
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
