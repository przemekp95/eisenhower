"""Recheck a development retriever against the committed bilingual refusal screen."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from app.rag.task049_evaluation import review_retrieval


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("directory", type=Path)
  parser.add_argument("candidate")
  args = parser.parse_args()
  data = json.loads((args.directory / "report.json").read_text())
  cases = (args.directory / "cases.jsonl").read_bytes()
  if sha256(cases).hexdigest() != data["dataset_cases_sha256"]:
    parser.error("Case digest mismatch.")
  rows = [json.loads(line) for line in cases.splitlines()]
  expected = {r["case_id"]: (r["language"], r["answerability"] == "no_answer") for r in rows}
  report = data["reports"][args.candidate]
  actual = {r["case_id"]: (r["language"], r["expected_no_answer"]) for r in report["cases"]}
  if len(expected) != len(rows) or expected != actual:
    parser.error("Case mismatch.")
  checks = review_retrieval(report, {r["case_id"] for r in rows if "category:adjacent" in r["tags"]})
  print(json.dumps(checks, indent=2))
  return 0 if all(checks.values()) else 1


if __name__ == "__main__":
  raise SystemExit(main())
