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


def test_complete_ranking_and_correct_refusals_pass(tmp_path, monkeypatch, capsys):
  from app.rag.evaluation import EvaluationCaseResult, evaluate_results

  def fill_hits(report):
    for row in report["cases"]:
      if not row["expected_no_answer"]:
        row.update(retrieved_document_ids=["doc"], retrieved_chunk_ids=["chunk"],
                   retrieved_content_versions=["v1"], actual_no_answer=False, result_mode="rag")
    report["metrics"] = evaluate_results(
      [EvaluationCaseResult.model_validate(row) for row in report["cases"]], k=5,
    )

  trial(tmp_path, monkeypatch, fill_hits)
  assert cli.main() == 0
  assert all(json.loads(capsys.readouterr().out).values())
