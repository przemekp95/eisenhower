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
  assert _absolute_checks(candidate, policy())["language_pl.complete_hit_min"]
  candidate["cases"][2]["retrieved_document_ids"] = ["a"]
  checks = _absolute_checks(candidate, policy())
  assert not checks["language_pl.complete_hit_min"]
  assert checks["language_en.complete_hit_min"] and checks["global.no_answer_accuracy_min"]


def test_retrieval_rate_uses_negative_denominator():
  candidate = measured()
  for i in (0, 50):
    candidate["cases"][i].update(actual_no_answer=False, retrieved_document_ids=["a", "b"])
  candidate["cases"][-1].update(actual_no_answer=False, retrieved_document_ids=["wrong"])
  candidate["metrics"]["no_answer_accuracy"] = .99
  checks = _absolute_checks(candidate, policy())
  assert checks["global.no_answer_accuracy_min"] and checks["global.false_accept_rate_max"]
  negatives = [r for r in candidate["cases"] if r["expected_no_answer"]]
  assert len(negatives) == 60
  for i in range(6):
    negatives[i].update(actual_no_answer=False, retrieved_document_ids=["wrong"])
    assert _absolute_checks(candidate, policy())["global.false_accept_rate_max"] is (i < 5)


def test_rounded_accuracy_cannot_hide_a_miss():
  candidate = measured()
  for index in (1, 2, 51):
    candidate["cases"][index].update(actual_no_answer=True, retrieved_document_ids=[])
  assert _absolute_checks(candidate, policy())["global.no_answer_accuracy_min"]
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
  trial["metrics"]["latency_ms"]["p95"] = 251
  assert not _absolute_checks(trial, policy())["latency.warm_p95_ms_max"]


def test_owner_reraised_retrieval_budget_and_rejects_only_above_it():
  # TASK-134 raises the independent retrieval limit only.
  assert policy()["latency"]["warm_p95_ms_max"] == 250.0
  assert policy()["latency"]["with_llm_p95_ms_max"] == 8000.0
  trial = measured()
  trial["metrics"]["latency_ms"]["p95"] = 250.0
  assert _absolute_checks(trial, policy())["latency.warm_p95_ms_max"]
  trial["metrics"]["latency_ms"]["p95"] = 250.01
  assert not _absolute_checks(trial, policy())["latency.warm_p95_ms_max"]


def test_rejected_candidate_names_failed_gate_without_private_cases():
  from app.rag.task049_evaluation import select_candidate
  trial = measured()
  trial["metrics"]["mrr"] = 0
  with pytest.raises(ValueError, match="global.mrr_at_k_min"):
    select_candidate({"candidate": trial}, policy())


def test_coverage_budget():
  p = policy()
  assert p["global"]["no_answer_accuracy_min"] == .95
  assert p["global"]["false_accept_rate_max"] == .10
  assert p["languages"]["complete_hit_min"] == .90
  assert p["answers"] == {"coverage_min": 56 / 64, "complete_min": 28 / 32}


def test_selection_rejection_preserves_counts_without_case_data(tmp_path):
  from scripts.run_task049_calibration import record_selection_failure
  trial = measured()
  for row in trial["cases"][21:28]:
    row.update(actual_no_answer=False, retrieved_document_ids=["private"])
  path = tmp_path / "failure.json"
  record_selection_failure(path, trial, policy(), "a"*40, "b"*64)
  data = json.loads(path.read_bytes())
  assert data["selected_candidate"] is None and data["status"] == "failed"
  assert data["counts"]["correct"] == 91 and data["counts"]["total"] == 100
  assert data["counts"]["false_accepts"] == 7
  assert data["counts"]["pl"] == {"complete": 19, "positive": 20}
  assert "global.false_accept_rate_max" in data["failed_gates"]
  assert "private" not in path.read_text()
  with pytest.raises(FileExistsError):
    record_selection_failure(path, trial, policy(), "a"*40, "b"*64)


@pytest.mark.parametrize("pl,en,passes", [(4, 4, True), (5, 3, False), (3, 5, False), (5, 4, False)])
def test_safe_refusals_per_language_and_overall(pl, en, passes):
  from app.rag.answer_audit import answer_checks
  rows, audit = [], {}
  for lang, misses in (("pl", pl), ("en", en)):
    for i in range(32):
      key = f"{lang}-{i}"
      rows.append(dict(case_id=key, language=lang, relevant_document_ids=["doc"],
                       expected_content_versions={"doc": "v"}, retrieved_chunk_ids=["a"],
                       retrieved_document_ids=["doc"], retrieved_content_versions=["v"]))
      audit[key] = dict(retrieved=[["a", "doc", "v"]], valid_context=True, valid_prompt=True,
                        answer_matches_claims=True, visible=["a"],
                        status="insufficient_evidence" if i < misses else "answered",
                        claims=[] if i < misses else [dict(citation_ids=["a"], version="v")],
                        citations=[] if i < misses else ["a"])
  checks = answer_checks(dict(cases=rows, answer_audit=audit), policy())
  assert checks["answers.every_claim_supported"]
  assert checks["answers.coverage"] is (pl + en <= 8)
  assert checks["answers.pl.complete"] is (pl <= 4)
  assert checks["answers.en.complete"] is (en <= 4)
  assert all(checks.values()) is passes


def test_selection_failure_separates_free_text_from_identifier_errors(tmp_path):
  from scripts.run_task049_calibration import record_selection_failure
  trial = measured()
  trial["cases"][21].update(actual_no_answer=False, retrieved_document_ids=["private"])
  details = [{"case_id": row["case_id"], "structured": index != 21}
             for index, row in enumerate(trial["cases"])]
  path = tmp_path / "failure.json"
  record_selection_failure(path, trial, policy(), "a"*40, "b"*64, details[::-1])
  data = json.loads(path.read_bytes())
  assert data["by_query_type"]["free_text"] == {"negative": 1, "false_accepts": 1, "false_refusals": 0}
  assert data["by_query_type"]["identifier"] == {"negative": 59, "false_accepts": 0, "false_refusals": 2}
  assert "private" not in path.read_text() and "pl-21" not in path.read_text()
