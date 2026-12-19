"""Read-only preflight for comparing raw TASK-050 calibration reports."""
import argparse
import json
from pathlib import Path

from app.rag.task050_path import CANDIDATE, DIRECT, expected_path, same_path


def identity(run):
  fields = ("dataset_cases_sha256", "dataset_documents_sha256", "source_git_sha",
            "policy_sha256", "evidence_scope", "model", "configurations")
  if (not isinstance(run, dict) or not all(run.get(key) for key in fields)
      or run.get("status") == "failed" or run.get("source_git_dirty")
      or not isinstance(run["model"], dict) or not run["model"].get("device")
      or not isinstance(run.get("reports"), dict) or set(run["reports"]) != {CANDIDATE}
      or not isinstance(run["reports"][CANDIDATE], dict)):
    raise ValueError("Missing or unusable TASK-050 provenance")
  report = run["reports"][CANDIDATE]
  mode = report.get("mode")
  verifier = report.get("semantic_verifier")
  paired = mode == "retrieval_plus_llm"
  if (mode not in ("retrieval_only", "retrieval_plus_llm")
      or (paired and (not isinstance(verifier, dict) or not verifier.get("profile")))
      or not same_path(report.get("execution_path"), expected_path(answer=DIRECT if paired else None))):
    raise ValueError("Unexpected TASK-050 execution path")
  return {**{key: run[key] for key in fields}, "mode": mode,
          "path": report["execution_path"], "verifier": verifier}


def compare(runs):
  first, *others = map(identity, runs)
  for other in others:
    differences = [key for key in first if not same_path(first[key], other[key])]
    if differences:
      raise ValueError("Incompatible evidence: " + ", ".join(differences))
  return first


if __name__ == "__main__":
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("reports", nargs="+", type=Path)
  try:
    print(json.dumps(compare(json.loads(p.read_bytes()) for p in parser.parse_args().reports),
                     indent=2, sort_keys=True))
  except (ValueError, OSError) as exc:
    parser.error(str(exc))
