#!/usr/bin/env python3
from __future__ import annotations

import argparse
from functools import partial
from hashlib import sha256
import json
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
  sys.path.insert(0, str(PROJECT_ROOT))

from scripts.run_task049_calibration import REPOSITORY_ROOT, run_calibration
from app.rag.hybrid import identifiers
from app.rag.retrieval_policy import current_policy
from app.rag.task049_evaluation import (
  Task049Dataset,
  _absolute_checks,
  _normalized_query,
  seed_commitment,
  build_task050_candidates,
  generate_task050_development_dataset,
)


POLICIES = PROJECT_ROOT / "evaluation/retrieval-task050-v1"
CONSUMPTION_REGISTRY = PROJECT_ROOT / "evaluation/retrieval-task050-v1/consumption"


def packet_commitment(policy: dict) -> str:
  """Immutable identity of a fresh packet: seed + frozen questions commitment."""
  return sha256(
    "\x1f".join((
      str(policy.get("qualification_seed_sha256")),
      str(policy.get("questions_sha256")),
    )).encode("utf-8"),
  ).hexdigest()


def claim_packet_consumption(registry: Path, commitment: str, output: Path) -> bool:
  """Atomically claim a fresh packet so it can never be evaluated twice.

  Review finding C2: file exclusivity on the output path alone allowed the
  same seed/questions/policy to be re-run under a different output filename
  or by concurrent processes. The claim is keyed by the packet commitment,
  created with O_EXCL so exactly one caller wins, and retained after failed
  or interrupted attempts.
  """
  registry.mkdir(parents=True, exist_ok=True)
  record = registry / f"{commitment}.json"
  try:
    handle = record.open("x", encoding="utf-8")
  except FileExistsError:
    return False
  with handle:
    json.dump({"packet_commitment": commitment, "output": str(output)}, handle)
  return True


def _same_policy(actual, expected):
  # Python treats true == 1, but these policies distinguish booleans from numeric thresholds.
  return json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True)


def check_policy(policy, *, replay):
  if not isinstance(policy, dict):
    raise ValueError("Expected a TASK-050 policy object")
  historical = json.loads((POLICIES / "policy-v2.json").read_bytes())
  if replay:
    if not _same_policy(policy, historical):
      raise ValueError("Replay requires the historical TASK-050 policy")
    return
  development = json.loads((POLICIES / "policy.json").read_bytes())
  reserved = {
    historical["qualification_seed_sha256"], historical["task049_validation_seed_sha256"],
    development["development_seed_sha256"],
    json.loads((PROJECT_ROOT / "evaluation/retrieval-task049-v1/policy.json").read_bytes())["calibration_seed_sha256"],
  }
  commitment = policy.get("qualification_seed_sha256")
  expected = dict(historical, schema_version="task050-policy-v3",
                  qualification_seed_sha256=commitment, questions_sha256=policy.get("questions_sha256"))
  if policy.get("schema_version") == "task050-policy-v4":
    expected = current_policy(expected)
  if not _same_policy(policy, expected) or not isinstance(commitment, str) or commitment in reserved:
    raise ValueError("Fresh qualification requires unchanged gates and a distinct seed")


def _dataset_version(policy: dict) -> str:
  return policy["schema_version"].replace("-policy-", "-qualification-")


def qualification_dataset(seed: bytes, policy: dict, path: Path) -> Task049Dataset:
  check_policy(policy, replay=False)
  raw = path.read_bytes()
  if seed_commitment(seed) != policy["qualification_seed_sha256"] or sha256(raw).hexdigest() != policy["questions_sha256"]:
    raise ValueError("Uncommitted qualification inputs")
  base = generate_task050_development_dataset(seed)
  replaceable = {
    c.case_id for c in base.cases
    if {"category:paraphrase", "category:no-answer-unstructured"}.intersection(c.tags)
  }
  rows = json.loads(raw)
  if not isinstance(rows, list) or len(rows) != len(replaceable):
    raise ValueError("Expected one replacement per invariant question")
  seen = {_normalized_query(c.task) for c in base.cases}
  replacements = {}
  for row in rows:
    if not isinstance(row, dict) or set(row) != {"case_id", "task"}:
      raise ValueError("Expected only case_id and task")
    key, text = row["case_id"], row["task"]
    if not isinstance(key, str) or key not in replaceable or key in replacements:
      raise ValueError("Unknown or duplicate qualification case")
    if not isinstance(text, str) or not text.strip() or len(text) > 2000:
      raise ValueError("Invalid qualification question")
    normalized = _normalized_query(text)
    if normalized in seen or identifiers(normalized):
      raise ValueError("Repeated question or unexpected identifier")
    seen.add(normalized)
    replacements[key] = text
  cases = tuple(c.model_copy(update={
    "task": replacements.get(c.case_id, c.task), "dataset_version": _dataset_version(policy),
  }) for c in base.cases)
  return Task049Dataset(cases, base.documents)


def main() -> int:
  parser = argparse.ArgumentParser(
    description="Run the exact-SHA TASK-050 single-use qualification candidate."
  )
  parser.add_argument("--seed-file", type=Path, required=True)
  parser.add_argument("--policy", type=Path, required=True)
  parser.add_argument("--output", type=Path, required=True)
  parser.add_argument("--repository-root", type=Path, default=REPOSITORY_ROOT)
  parser.add_argument("--mongo-uri", default="mongodb://127.0.0.1:27017/?directConnection=true")
  parser.add_argument("--qdrant-url", default="http://127.0.0.1:6333")
  parser.add_argument("--model-name", default="BAAI/bge-m3")
  parser.add_argument("--model-revision", default="5617a9f61b028005a4858fdac845db406aefb181")
  parser.add_argument("--device", default="cuda")
  mode = parser.add_mutually_exclusive_group(required=True)
  mode.add_argument("--replay", action="store_true", help="Historical v2 evidence only")
  mode.add_argument("--questions", type=Path, help="Frozen v4 or legacy v3 replacement questions")
  args = parser.parse_args()
  raw = args.policy.read_bytes()
  policy = json.loads(raw)
  check_policy(policy, replay=args.replay)
  factory = (generate_task050_development_dataset if args.replay else
             partial(qualification_dataset, policy=policy, path=args.questions))
  if not args.replay:
    # Single-use enforcement (review C2): claim the packet before any
    # evaluation work; the claim survives failures and interrupts.
    commitment = packet_commitment(policy)
    if not claim_packet_consumption(CONSUMPTION_REGISTRY, commitment, args.output):
      raise ValueError(
        "Fresh qualification packet already consumed: "
        f"{commitment} (see {CONSUMPTION_REGISTRY})"
      )
  result = run_calibration(
    expected_policy_sha256=sha256(raw).hexdigest(),
    repository_root=args.repository_root.resolve(),
    seed_path=args.seed_file.resolve(),
    policy_path=args.policy.resolve(),
    output_path=args.output.resolve(),
    mongo_uri=args.mongo_uri,
    qdrant_url=args.qdrant_url,
    model_name=args.model_name,
    model_revision=args.model_revision,
    device=args.device,
    dataset_factory=factory,
    candidate_factory=build_task050_candidates,
    seed_commitment_field="qualification_seed_sha256",
    schema_version="task050-replay-v1" if args.replay else _dataset_version(policy),
    evidence_scope="historical_replay_only" if args.replay else "synthetic_local_physical_qualification",
  )
  if args.replay:
    return 0

  # Calibration selects on quality alone. Fresh qualification also requires the absolute p95 gate.
  candidate, = policy["candidates"]
  checks = _absolute_checks(result["reports"][candidate], policy)
  checks["selected_candidate"] = result["selected_candidate"] == candidate
  failed = [name for name, passed in checks.items() if not passed]
  if failed:
    print("TASK-050 qualification failed: " + ", ".join(failed), file=sys.stderr)
    return 1
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
