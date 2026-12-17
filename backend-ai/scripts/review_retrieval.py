"""Recheck a development retriever against the committed bilingual refusal screen."""
import argparse
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path

from app.rag.evaluation import EvaluationCaseResult, evaluate_results
from app.rag.golden import parse_golden_dataset
from app.rag.retrieval_policy import current_policy, retrieval_stage_p95
from app.rag.task049_evaluation import aggregate_repeated_reports, review_retrieval, validation_gate


def verify_report(questions, report):
  """Recompute top-five metrics and bind each result to the original development case."""
  expected = {q.case_id: q for q in questions}
  if report["mode"] != "retrieval_only" or report["dataset_version"] != questions[0].dataset_version:
    raise ValueError("Wrong dataset or evaluation mode")
  results = []
  for row in report["cases"]:
    result = EvaluationCaseResult.model_validate(row, strict=True)
    question = expected.pop(result.case_id)
    if (question.split != "dev" or result.split != question.split
        or result.language != question.language
        or result.expected_no_answer != (question.answerability == "no_answer")
        or result.relevant_document_ids != question.relevant_document_ids
        or result.forbidden_document_ids != question.forbidden_document_ids
        or result.stale_document_ids != question.stale_document_ids
        or result.expected_content_versions != question.expected_content_versions):
      raise ValueError("Case mismatch")
    count = len(result.retrieved_document_ids)
    if (count > 5 or len(result.retrieved_chunk_ids) != count
        or len(result.retrieved_content_versions) != count
        or result.actual_no_answer != (count == 0)
        or result.result_mode != ("rag" if count else "no_answer")
        or not isfinite(result.latency_ms)):
      raise ValueError("Inconsistent retrieval result")
    results.append(result)
  if expected or evaluate_results(results, k=5) != report["metrics"]:
    raise ValueError("Incomplete cases or inconsistent metrics")


def _policy():
  path = Path(__file__).resolve().parents[1] / "evaluation/retrieval-task049-v1/policy.json"
  return current_policy(json.loads(path.read_bytes()))


def _development_checks(questions, report, stage):
  adjacent = {q.case_id for q in questions
              if {"category:adjacent", "category:fresh-adjacent"}.intersection(q.tags)}
  return review_retrieval(report, adjacent, stage=stage)


def _series(data, questions, name):
  keys = [f"{name}-{i}" for i in range(5)]
  found = {key for key in data["reports"]
           if key.rpartition("-")[0] == name and key.rpartition("-")[2].isdigit()}
  if found != set(keys):
    raise ValueError("Expected exactly five numbered runs")
  configs = [data["configurations"][key] for key in keys]
  if not isinstance(configs[0], dict) or not configs[0] or any(c != configs[0] for c in configs):
    raise ValueError("Inconsistent retrieval configuration")
  runs = [data["reports"][key] for key in keys]
  for run in runs:
    verify_report(questions, run)
  stage = retrieval_stage_p95(configs[0], runs)
  cleaned = [{k: v for k, v in run.items() if k != "retrieval_latencies_ms"} for run in runs]
  return aggregate_repeated_reports(cleaned), stage


def compare_series(data, questions, candidate, incumbent):
  """Apply validation thresholds to development data without opening validation."""
  if candidate == incumbent:
    raise ValueError("Expected distinct retrieval series")
  trial, stage = _series(data, questions, candidate)
  reference, reference_stage = _series(data, questions, incumbent)
  p95 = trial["metrics"]["latency_ms"]["p95"]
  baseline = reference["metrics"]["latency_ms"]["p95"]
  if min(p95, baseline) <= 0:
    raise ValueError("Expected positive measured p95 values")
  gate = validation_gate(trial, reference, _policy(), stage=stage, reference_stage=reference_stage)
  pooled = dict(trial, cases=trial["repetitions"][0]["cases"])
  screen = _development_checks(questions, pooled, stage)
  gate["checks"].update({f"development.{key}": passed for key, passed in screen.items()})
  return {
    "scope": "development_only",
    "checks": gate["checks"],
    "candidate_p95_ms": p95,
    "retrieval_p95_ms": stage or p95,
    "incumbent_p95_ms": baseline,
    "incumbent_retrieval_p95_ms": reference_stage or baseline,
    "p95_ratio": (stage or p95) / (reference_stage or baseline),
  }


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("directory", type=Path)
  parser.add_argument("candidate")
  parser.add_argument("--incumbent", help="Compare two development series with suffixes -0 through -4")
  args = parser.parse_args()
  data = json.loads((args.directory / "report.json").read_text())
  cases = (args.directory / "cases.jsonl").read_bytes()
  if sha256(cases).hexdigest() != data["dataset_cases_sha256"]:
    parser.error("Case digest mismatch.")
  try:
    questions = parse_golden_dataset(cases.decode())
    if args.incumbent is not None:
      comparison = compare_series(data, questions, args.candidate, args.incumbent)
      print(json.dumps(comparison, indent=2))
      return 0 if all(comparison["checks"].values()) else 1
    report = data["reports"][args.candidate]
    verify_report(questions, report)
    config = data.get("configurations", {}).get(args.candidate, {})
    stage = retrieval_stage_p95(config, [report])
    checks = _development_checks(questions, report, stage)
  except (KeyError, TypeError, ValueError) as error:
    parser.error(f"Invalid development report: {error}")
  print(json.dumps(checks, indent=2))
  return 0 if all(checks.values()) else 1


if __name__ == "__main__":
  raise SystemExit(main())
