"""Development checks must follow the actual ranked hits."""
import json
from hashlib import sha256
import sys

import pytest

from app.rag.golden_runner import RetrievalGoldenRunner
from app.rag.golden import GoldenCase
from scripts import review_retrieval as cli


class Empty:
  def retrieve(self, query):
    return []


def trial(tmp_path, monkeypatch, change):
  questions = [
    GoldenCase(dataset_version="test", case_id=f"{lang}-{i}", tenant_id="t", user_id="u",
               language=lang, task=f"Query {i}", answerability="no_answer" if i else "answerable",
               relevant_document_ids=[] if i else ["doc"],
               tags=["category:fresh-adjacent" if i else "category:positive"])
    for lang in ("pl", "en") for i in range(21)
  ]
  content = "".join(q.model_dump_json() + "\n" for q in questions).encode()
  report = RetrievalGoldenRunner(Empty()).run(questions, k=5)
  change(report)
  (tmp_path / "cases.jsonl").write_bytes(content)
  (tmp_path / "report.json").write_text(json.dumps({
    "dataset_cases_sha256": sha256(content).hexdigest(), "reports": {"cpu": report},
  }))
  monkeypatch.setattr(sys, "argv", ["review", str(tmp_path), "cpu"])


def test_refusal_cannot_replace_recall(tmp_path, monkeypatch, capsys):
  trial(tmp_path, monkeypatch, lambda _: None)
  assert cli.main() == 1
  checks = json.loads(capsys.readouterr().out)
  assert checks["global.refusal"] and checks["adjacent.refusal"]
  assert checks["en.sample"] and checks["pl.sample"]
  assert not checks["global.recall_at_k_min"]


@pytest.mark.parametrize("change", [
  lambda r: r["metrics"].update(recall_at_k=1.0),
  lambda r: r["cases"].append(r["cases"][0]),
  lambda r: r["cases"][1].update(actual_no_answer=False),
  lambda r: r["cases"][0].update(relevant_document_ids=["different"]),
  lambda r: r["cases"][0].update(forbidden_document_ids=["different"]),
  lambda r: r["cases"][0].update(latency_ms=float("nan")),
  lambda r: r["cases"][0].update(retrieved_content_versions=["orphan"]),
])
def test_inconsistent_rankings_are_invalid_input(tmp_path, monkeypatch, change):
  trial(tmp_path, monkeypatch, change)
  with pytest.raises(SystemExit) as exc:
    cli.main()
  assert exc.value.code == 2


def fill_hits(report):
  from app.rag.evaluation import EvaluationCaseResult, evaluate_results

  for row in report["cases"]:
    if not row["expected_no_answer"]:
      row.update(retrieved_document_ids=["doc"], retrieved_chunk_ids=["chunk"],
                 retrieved_content_versions=["v1"], actual_no_answer=False, result_mode="rag")
  report["metrics"] = evaluate_results(
    [EvaluationCaseResult.model_validate(row) for row in report["cases"]], k=5,
  )


def test_complete_ranking_and_correct_refusals_pass(tmp_path, monkeypatch, capsys):
  trial(tmp_path, monkeypatch, fill_hits)
  assert cli.main() == 0
  assert all(json.loads(capsys.readouterr().out).values())


def paired_trial(tmp_path, monkeypatch, latency):
  trial(tmp_path, monkeypatch, lambda _: None)
  path = tmp_path / "report.json"
  data = json.loads(path.read_text())
  original = data.pop("reports")["cpu"]
  data.update(configurations={}, reports={})
  for name, duration in (("fast", latency), ("reference", 200)):
    for i in range(5):
      key = f"{name}-{i}"
      run = json.loads(json.dumps(original))
      for row in run["cases"]:
        row["latency_ms"] = duration
      fill_hits(run)
      data["reports"][key] = run
      data["configurations"][key] = {"strategy": name}
  path.write_text(json.dumps(data))
  monkeypatch.setattr(sys, "argv", ["review", str(tmp_path), "fast", "--incumbent", "reference"])
  return path


@pytest.mark.parametrize(("latency", "code"), [(120, 0), (121, 1)])
def test_paired_screen_enforces_relative_budget_even_below_owner_reraised_limit(tmp_path, monkeypatch, capsys, latency, code):
  paired_trial(tmp_path, monkeypatch, latency)
  assert cli.main() == code
  result = json.loads(capsys.readouterr().out)
  assert result["checks"]["latency.warm_p95_ms_max"]
  assert result["checks"]["latency.incumbent_ratio_max"] == (code == 0)
  assert result["p95_ratio"] == latency / 200


@pytest.mark.parametrize("change", [
  lambda data: data["reports"].pop("reference-4"),
  lambda data: data["reports"].update({"fast-5": data["reports"]["fast-0"]}),
  lambda data: data["configurations"]["fast-2"].update(strategy="other"),
  lambda data: data["reports"]["reference-1"]["cases"][0].update(language="en"),
  lambda data: data["reports"]["fast-3"]["metrics"]["latency_ms"].update(p95=1),
])
def test_paired_screen_rejects_mixed_or_invalid_runs(tmp_path, monkeypatch, change, capsys):
  path = paired_trial(tmp_path, monkeypatch, 100)
  data = json.loads(path.read_text())
  change(data)
  path.write_text(json.dumps(data))
  with pytest.raises(SystemExit) as exc:
    cli.main()
  assert exc.value.code == 2
  assert "Invalid development report" in capsys.readouterr().err


def test_paired_screen_keeps_required_adjacent_examples(tmp_path, monkeypatch, capsys):
  path = paired_trial(tmp_path, monkeypatch, 100)
  cases = tmp_path / "cases.jsonl"
  cases.write_bytes(cases.read_bytes().replace(b"fresh-adjacent", b"unrelated"))
  data = json.loads(path.read_text())
  data["dataset_cases_sha256"] = sha256(cases.read_bytes()).hexdigest()
  path.write_text(json.dumps(data))
  assert cli.main() == 1
  assert not json.loads(capsys.readouterr().out)["checks"]["development.pl.sample"]


def semantic_trial(tmp_path, monkeypatch, retrieval, total):
  path = paired_trial(tmp_path, monkeypatch, total)
  data = json.loads(path.read_text())
  for i in range(5):
    key = f"fast-{i}"
    data["configurations"][key]["semantic_verifier"] = {"kind": "llm", "model": "local"}
    run = data["reports"][key]
    run["retrieval_latencies_ms"] = {row["case_id"]: retrieval for row in run["cases"]}
    reference = data["reports"][f"reference-{i}"]
    for row in reference["cases"]:
      row["latency_ms"] = 500
    fill_hits(reference)
  path.write_text(json.dumps(data))
  return path


@pytest.mark.parametrize(("retrieval", "total", "code"), [
  (250, 3000.01, 0), (250, 5000, 0), (250.01, 300, 1), (100, 5000.01, 0),
  (250, 8000, 0), (100, 8000.01, 1),
])
def test_llm_requires_both_stage_budgets(tmp_path, monkeypatch, capsys, retrieval, total, code):
  semantic_trial(tmp_path, monkeypatch, retrieval, total)
  assert cli.main() == code
  result = json.loads(capsys.readouterr().out)
  assert result["checks"]["latency.retrieval_p95_ms_max"] == (retrieval <= 250)
  assert result["checks"]["latency.warm_p95_ms_max"] == (total <= 8000)


@pytest.mark.parametrize("value", [None, False, 0, 201, float("nan")])
def test_llm_requires_valid_per_case_stage_evidence(tmp_path, monkeypatch, value):
  path = semantic_trial(tmp_path, monkeypatch, 100, 200)
  data = json.loads(path.read_text())
  timings = data["reports"]["fast-3"]["retrieval_latencies_ms"]
  if value is None:
    timings.pop("pl-0")
  else:
    timings["pl-0"] = value
  path.write_text(json.dumps(data))
  with pytest.raises(SystemExit) as exc:
    cli.main()
  assert exc.value.code == 2


@pytest.mark.parametrize(("stage", "expected"), [(35, 0), (66, 1)])
def test_ratio_compares_retrieval_on_both_sides(tmp_path, monkeypatch, capsys, stage, expected):
  path = semantic_trial(tmp_path, monkeypatch, stage, 188.26)
  data = json.loads(path.read_text())
  for i in range(5):
    reference = data["reports"][f"reference-{i}"]
    for row in reference["cases"]:
      row["latency_ms"] = 109.61
    fill_hits(reference)
  path.write_text(json.dumps(data))
  assert cli.main() == expected
  assert json.loads(capsys.readouterr().out)["p95_ratio"] == stage / 109.61
