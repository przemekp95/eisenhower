import copy

import pytest

from app.rag.task049_evaluation import (
  aggregate_repeated_reports,
  select_candidate,
  validation_gate,
)


POLICY = {
  "global": {"recall_at_k_min": 0.9, "mrr_at_k_min": 0.8, "no_answer_accuracy_min": 1.0},
  "languages": {"recall_at_k_min": 0.85, "mrr_at_k_min": 0.75},
  "safety": {
    "forbidden_hit_rate_max": 0.0,
    "stale_hit_rate_max": 0.0,
    "isolation_violation_rate_max": 0.0,
    "document_duplicate_rate_max": 0.0,
  },
  "latency": {"warm_p95_ms_max": 100.0, "incumbent_ratio_max": 0.6},
  "non_inferiority": {"global_min_delta": -0.02, "language_min_delta": -0.03},
}


def report(*, recall=0.92, mrr=0.84, no_answer=1.0, p95=60.0):
  return {
    "metrics": {
      "recall_at_k": recall,
      "mrr": mrr,
      "no_answer_accuracy": no_answer,
      "forbidden_hit_rate": 0.0,
      "stale_hit_rate": 0.0,
      "isolation_violation_rate": 0.0,
      "document_duplicate_rate": 0.0,
      "latency_ms": {"p95": p95},
      "by_language": {
        "pl": {"recall_at_k": recall, "mrr": mrr},
        "en": {"recall_at_k": recall, "mrr": mrr},
      },
    }
  }


def test_calibration_selection_requires_quality_no_answer_and_zero_tolerance_safety():
  unsafe = report(recall=0.99, mrr=0.99)
  unsafe["metrics"]["forbidden_hit_rate"] = 0.01
  misses_no_answer = report(recall=0.98, mrr=0.95, no_answer=0.99)
  selected = report(recall=0.93, mrr=0.86)

  assert select_candidate({
    "unsafe": unsafe,
    "misses-no-answer": misses_no_answer,
    "selected": selected,
  }, POLICY) == "selected"


def test_calibration_selection_fails_closed_when_no_candidate_passes():
  with pytest.raises(ValueError, match="no candidate"):
    select_candidate({"bad": report(no_answer=0.75)}, POLICY)


def test_validation_gate_checks_absolute_non_inferiority_and_latency_ratio():
  challenger = report(recall=0.92, mrr=0.84, p95=60.0)
  incumbent = report(recall=0.93, mrr=0.85, p95=110.0)

  gate = validation_gate(challenger, incumbent, POLICY)

  assert gate["passed"] is True
  assert all(gate["checks"].values())


@pytest.mark.parametrize(
  ("path", "value"),
  [
    (("metrics", "recall_at_k"), 0.89),
    (("metrics", "mrr"), 0.79),
    (("metrics", "no_answer_accuracy"), 0.99),
    (("metrics", "by_language", "pl", "mrr"), 0.74),
    (("metrics", "forbidden_hit_rate"), 0.01),
    (("metrics", "document_duplicate_rate"), 0.01),
    (("metrics", "latency_ms", "p95"), 101.0),
  ],
)
def test_validation_gate_fails_each_absolute_boundary(path, value):
  challenger = report()
  target = challenger
  for key in path[:-1]:
    target = target[key]
  target[path[-1]] = value

  assert validation_gate(challenger, report(p95=200.0), POLICY)["passed"] is False


def test_validation_gate_fails_language_non_inferiority_and_latency_ratio():
  challenger = report(p95=61.0)
  incumbent = report(recall=0.96, mrr=0.90, p95=100.0)
  challenger["metrics"]["by_language"]["pl"]["mrr"] = 0.86

  gate = validation_gate(challenger, incumbent, POLICY)

  assert gate["passed"] is False
  assert gate["checks"]["language_pl.mrr_non_inferiority"] is False
  assert gate["checks"]["latency.incumbent_ratio_max"] is False


def test_validation_gate_fails_closed_on_missing_metrics():
  challenger = copy.deepcopy(report())
  del challenger["metrics"]["by_language"]["en"]

  with pytest.raises(ValueError, match="invalid TASK-049 metrics"):
    validation_gate(challenger, report(), POLICY)


def test_validation_aggregation_requires_five_identical_quality_repetitions():
  repetitions = []
  for index in range(5):
    current = report(p95=50.0 + index)
    current["dataset_version"] = "task049-synthetic-validation-v1"
    current["cases"] = [{
      "case_id": "case-1",
      "retrieved_document_ids": ["doc-1"],
      "latency_ms": 45.0 + index,
    }]
    repetitions.append(current)

  aggregated = aggregate_repeated_reports(repetitions)

  assert aggregated["repetition_count"] == 5
  assert aggregated["metrics"]["latency_ms"]["p95"] == 49.0
  assert aggregated["metrics"]["recall_at_k"] == 0.92


def test_validation_aggregation_fails_closed_on_quality_drift():
  repetitions = []
  for _ in range(5):
    current = report()
    current["dataset_version"] = "task049-synthetic-validation-v1"
    current["cases"] = [{"case_id": "case-1", "retrieved_document_ids": ["doc-1"]}]
    repetitions.append(current)
  repetitions[-1]["cases"][0]["retrieved_document_ids"] = ["doc-2"]

  with pytest.raises(ValueError, match="quality drift"):
    aggregate_repeated_reports(repetitions)


def test_refusals_do_not_hide_adjacent_errors_or_empty_slices():
  from app.rag.task049_evaluation import refusal_checks
  rows = [dict(case_id=str(i), expected_no_answer=True, actual_no_answer=i > 1) for i in range(40)]
  adjacent = {str(i) for i in range(20)}
  checks = refusal_checks(rows, adjacent)
  assert checks == {"global.refusal": True, "adjacent.refusal": False}
  rows[0]["actual_no_answer"] = True
  assert all(refusal_checks(rows, adjacent).values())
  assert not all(refusal_checks(rows, set()).values())
  assert not all(refusal_checks(rows, adjacent | {"missing"}).values())
  assert not all(refusal_checks(rows + rows, adjacent).values())


def test_next_retrieval_gate_preserves_safety_and_rejects_bad_ranking():
  from app.rag.task049_evaluation import review_retrieval
  trial = report(no_answer=.97)
  trial["cases"] = [dict(case_id=str(i), expected_no_answer=i < 48, actual_no_answer=1 < i < 48,
                         relevant_document_ids=[] if i < 48 else ["a"],
                         retrieved_document_ids=[] if 1 < i < 48 else ["a"],
                         language="pl" if i % 2 else "en") for i in range(80)]
  hard = {str(i) for i in range(48)}
  assert review_retrieval(trial, hard)["global.false_accept_rate_max"]
  assert all(review_retrieval(trial, hard).values())
  for row in trial["cases"][:2]:
    row.update(actual_no_answer=True, retrieved_document_ids=[])
  trial["metrics"]["no_answer_accuracy"] = 1
  assert all(review_retrieval(trial, hard).values())
  trial["metrics"]["forbidden_hit_rate"] = .001
  assert not all(review_retrieval(trial, hard).values())
  trial["metrics"]["forbidden_hit_rate"] = 0
  trial["metrics"]["recall_at_k"] = .89
  assert not all(review_retrieval(trial, hard).values())


@pytest.mark.parametrize("value", [None, -1, True, "2", float("inf"), float("nan")])
def test_pool_requires_a_real_latency_for_each_result(value):
  row = dict(case_id="q", latency_ms=20)
  reports = [dict(report(), dataset_version="dev", cases=[row.copy()]) for _ in range(5)]
  if value is None:
    del reports[2]["cases"][0]["latency_ms"]
  else:
    reports[2]["cases"][0]["latency_ms"] = value
  with pytest.raises(ValueError, match="latency"):
    aggregate_repeated_reports(reports)


def test_pool_never_substitutes_run_percentiles_for_raw_samples():
  reports = [dict(report(), dataset_version="dev", cases=[{"case_id": "q"}])] * 5
  with pytest.raises(ValueError, match="latency"):
    aggregate_repeated_reports(reports)


@pytest.mark.parametrize("p95", [0, -1, True, float("inf"), float("-inf"), float("nan")])
def test_unmeasured_candidate_cannot_be_selected_or_pass_validation(p95):
  candidate = report(p95=p95)
  gate = validation_gate(candidate, report(p95=110), POLICY)
  assert not gate["passed"]
  assert not gate["checks"]["latency.warm_p95_ms_max"]
  assert not gate["checks"]["latency.incumbent_ratio_max"]
  with pytest.raises(ValueError, match="no candidate"):
    select_candidate({"invalid": candidate}, POLICY)


@pytest.mark.parametrize("p95", [0, -1, True, float("inf"), float("nan")])
def test_reference_must_have_a_positive_finite_measured_p95(p95):
  gate = validation_gate(report(p95=0.5), report(p95=p95), POLICY)
  assert not gate["passed"]
  assert not gate["checks"]["latency.incumbent_ratio_max"]


def test_slow_measured_candidate_remains_eligible_for_quality_selection():
  measured = report(p95=125.01)
  assert select_candidate({"invalid": report(p95=0), "measured": measured}, POLICY) == "measured"
  assert not validation_gate(measured, report(p95=250), POLICY)["passed"]


def test_review_screen_sources_the_qualification_gate_from_one_place(monkeypatch):
  # Review finding M2: the development screen used to duplicate the owner's
  # 250 ms gate literal. It must derive every threshold from the shared
  # qualification policy, so a future gate decision applies to both paths.
  from app.rag.retrieval_policy import current_policy
  from app.rag.task049_evaluation import review_retrieval

  base = {
    "global": {"recall_at_k_min": .90, "mrr_at_k_min": .80},
    "languages": {"recall_at_k_min": .85, "mrr_at_k_min": .75},
    "latency": {"warm_p95_ms_max": 0},  # placeholder; must be overridden by the policy
    "safety": {"forbidden_hit_rate_max": 0, "stale_hit_rate_max": 0,
               "isolation_violation_rate_max": 0, "document_duplicate_rate_max": 0},
  }
  assert current_policy(base)["latency"]["warm_p95_ms_max"] == 250.0

  trial = report(no_answer=1.0, p95=250.0)
  trial["cases"] = [dict(case_id=str(i), expected_no_answer=i < 48, actual_no_answer=1 < i < 48,
                         relevant_document_ids=[] if i < 48 else ["a"],
                         retrieved_document_ids=[] if 1 < i < 48 else ["a"],
                         language="pl" if i % 2 else "en") for i in range(80)]
  for row in trial["cases"][:2]:
    row.update(actual_no_answer=True, retrieved_document_ids=[])
  adjacent = {str(i) for i in range(48)}

  # The screen's verdict must agree with the shared policy boundary: a report
  # just at the gate passes, just above it fails the latency check.
  assert review_retrieval(trial, adjacent)["latency.warm_p95_ms_max"]
  trial["metrics"]["latency_ms"]["p95"] = 250.01
  assert not review_retrieval(trial, adjacent)["latency.warm_p95_ms_max"]

  # Sensitivity: the screen must not carry its own copy of the literal. The
  # placeholder passed into current_policy is irrelevant to the gate; if the
  # screen kept a duplicated 250 literal instead of sourcing it, changing the
  # shared constant would leave the screen screening against the stale value.
  trial["metrics"]["latency_ms"]["p95"] = 150.0  # passes the real 250 gate
  from app.rag import task049_evaluation as evaluation_module
  real = evaluation_module.current_policy

  def shifted(base_policy):
    policy = real(base_policy)
    policy["latency"]["warm_p95_ms_max"] = 100.0
    return policy

  # review_retrieval resolves current_policy through its own module namespace.
  monkeypatch.setattr(evaluation_module, "current_policy", shifted)
  assert not review_retrieval(trial, adjacent)["latency.warm_p95_ms_max"]
