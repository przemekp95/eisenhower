#!/usr/bin/env python3
from __future__ import annotations

import os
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
from app.rag.hybrid import identifiers, morph_tokenizer_identity, require_morph_tokenizer
from app.rag.hybrid import PrivateVllmReranker
from app.rag.retrieval_policy import current_policy
from app.rag.task049_evaluation import (
  Task049Dataset,
  _absolute_checks,
  _normalized_query,
  seed_commitment,
  build_task050_candidates, build_formal_candidates,
  generate_task050_development_dataset,
)


POLICIES = PROJECT_ROOT / "evaluation/retrieval-task050-v1"
CONSUMPTION_REGISTRY = PROJECT_ROOT / "evaluation/retrieval-task050-v1/consumption"
# Review finding I6: the qualified candidate keeps its BGE-M3 identity, so a
# fresh run may only execute the frozen model and the checkout whose code is
# actually imported. Overrides that would qualify a different implementation
# are refused instead of silently changing the qualified algorithm.
from app.rag.task050_path import FROZEN_MODEL_NAME, FROZEN_MODEL_REVISION
REPLAY_MODELS = (
  (FROZEN_MODEL_NAME, FROZEN_MODEL_REVISION),
  ("sentence-transformers/all-MiniLM-L6-v2", "393f37848ae36a5c57733e5b78b4560f1d8ba2f0"),
)


def executed_repository_root() -> Path:
  """Resolve the repository checkout whose application code is imported."""
  from app.rag import task049_evaluation

  return Path(task049_evaluation.__file__).resolve().parents[3]


def formal_factory():
  ranker = PrivateVllmReranker("http://127.0.0.1:8011", os.environ.get("RERANKER_API_KEY", ""))
  return partial(build_formal_candidates, reranker=ranker)


def require_fresh_inputs(args) -> None:
  """Reject repository-root and model overrides on the fresh qualification path."""
  executed = executed_repository_root()
  if args.repository_root.resolve() != executed:
    raise ValueError(
      "Fresh qualification requires --repository-root to match the executed "
      f"checkout {executed}, not {args.repository_root.resolve()}"
    )
  frozen = (FROZEN_MODEL_NAME, FROZEN_MODEL_REVISION)
  if (args.model_name, args.model_revision) not in REPLAY_MODELS:
    raise ValueError(
      "Fresh qualification requires the frozen candidate model; arbitrary "
      f"model overrides are not registered: {(args.model_name, args.model_revision)}"
    )


def packet_commitment(policy: dict) -> str:
  """Immutable identity of a fresh packet: seed + frozen questions commitment."""
  return sha256(
    "\x1f".join((
      str(policy.get("qualification_seed_sha256")),
      str(policy.get("questions_sha256")),
    )).encode("utf-8"),
  ).hexdigest()


def claim_packet_consumption(
  registry: Path, commitment: str, output: Path, *, durable: bool = False
) -> bool:
  """Atomically claim a fresh packet so it can never be evaluated twice.

  Review finding C2: file exclusivity on the output path alone allowed the
  same seed/questions/policy to be re-run under a different output filename
  or by concurrent processes. The claim is keyed by the packet commitment,
  created with O_EXCL so exactly one caller wins, and retained after failed
  or interrupted attempts.

  Review finding I2: the default registry lives inside the checkout, so it
  only enforces single use within that checkout. Sealed validation must pass
  --consumption-registry pointing at one durable location shared by every
  checkout; the claim record then states whether it enforced durable use.
  """
  registry.mkdir(parents=True, exist_ok=True)
  record = registry / f"{commitment}.json"
  try:
    handle = record.open("x", encoding="utf-8")
  except FileExistsError:
    return False
  with handle:
    json.dump({"packet_commitment": commitment, "output": str(output),
               "durable_registry": bool(durable)}, handle)
  return True


def _same_policy(actual, expected):
  # Python treats true == 1, but these policies distinguish booleans from numeric thresholds.
  return json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True)


def check_policy(policy, *, replay, historical_commitments=()):
  if not isinstance(policy, dict):
    raise ValueError("Expected a TASK-050 policy object")
  historical = json.loads((POLICIES / "policy-v2.json").read_bytes())
  if replay:
    if _same_policy(policy, historical):
      return
    # Review finding I7: a legacy v3 policy is replay-only and must carry an
    # independently registered historical commitment; a freshly constructed
    # v3 policy can never pass.
    commitment = policy.get("qualification_seed_sha256")
    expected = dict(
      historical, schema_version="task050-policy-v3",
      qualification_seed_sha256=commitment,
      questions_sha256=policy.get("questions_sha256"),
    )
    if (not _same_policy(policy, expected)
        or not isinstance(commitment, str)
        or commitment not in historical_commitments):
      raise ValueError(
        "Replay requires the historical TASK-050 policy or a registered "
        "historical v3 commitment"
      )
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
  # Review finding I7: a fresh run must evaluate the v4 decision gates. A
  # newly constructed legacy v3 policy has no independently registered
  # historical commitment, so it cannot use the fresh path; previously frozen
  # v3 evidence belongs to the explicit --replay mode instead.
  if policy.get("schema_version") != "task050-policy-v4":
    raise ValueError(
      "Fresh qualification requires task050-policy-v4; historical v3 packets "
      "are replay-only and keep their registered historical commitment"
    )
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
  parser.add_argument("--model-name", default=FROZEN_MODEL_NAME)
  parser.add_argument("--model-revision", default=FROZEN_MODEL_REVISION)
  parser.add_argument("--device", default="cuda")
  # Review finding I2: bind the single-use claim to one durable registry
  # shared by all checkouts. Without it the claim is checkout-local only.
  parser.add_argument("--consumption-registry", type=Path, default=None,
                      help="Durable single-use claim registry shared across checkouts")
  mode = parser.add_mutually_exclusive_group(required=True)
  mode.add_argument("--replay", action="store_true",
                    help="Historical evidence only (registered v2 policy or v3 commitment)")
  mode.add_argument("--replay-v3-commitment", type=str, default=None,
                    help="Independently registered historical v3 seed commitment for --replay")
  mode.add_argument("--questions", type=Path, help="Frozen v4 replacement questions")
  args = parser.parse_args()
  raw = args.policy.read_bytes()
  policy = json.loads(raw)
  check_policy(policy, replay=args.replay,
               historical_commitments=({args.replay_v3_commitment}
                                       if args.replay_v3_commitment else set()))
  if args.replay:
    if (args.model_name, args.model_revision) not in REPLAY_MODELS:
      raise ValueError(
        f"Replay requires a registered historical model: {(args.model_name, args.model_revision)}"
      )
  else:
    # Review finding I6: the executed checkout and the frozen model identity
    # must match before any packet is claimed or evaluated.
    require_fresh_inputs(args)
    fresh_factory = formal_factory()
  factory = (generate_task050_development_dataset if args.replay else
             partial(qualification_dataset, policy=policy, path=args.questions))
  tokenizer_identity = None
  if not args.replay:
    # Review finding I5: refuse a formal run when Morfeusz2 is unavailable
    # instead of silently qualifying the regex fallback; a run that cannot
    # tokenize must not consume the packet either.
    require_morph_tokenizer()
    tokenizer_identity = morph_tokenizer_identity()
    # Single-use enforcement (review C2): claim the packet before any
    # evaluation work; the claim survives failures and interrupts.
    # Review finding I2: a shared durable registry makes single use
    # independent of the checkout a runner happens to execute from.
    registry = args.consumption_registry or CONSUMPTION_REGISTRY
    commitment = packet_commitment(policy)
    if not claim_packet_consumption(
      registry, commitment, args.output, durable=args.consumption_registry is not None
    ):
      raise ValueError(
        "Fresh qualification packet already consumed: "
        f"{commitment} (see {registry})"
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
    candidate_factory=build_task050_candidates if args.replay else fresh_factory,
    seed_commitment_field="qualification_seed_sha256",
    tokenizer_identity=tokenizer_identity,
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
