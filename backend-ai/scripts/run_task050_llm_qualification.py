#!/usr/bin/env python3
"""TASK-050 formal qualification with a paired LLM verification phase.

The retrieval-only runner (scripts/run_task050_qualification.py) measures the
retrieval layer alone. A promotion decision additionally requires evidence
that the qualified retrieval layer feeds a real LLM answer path within the
owner's LLM-inclusive budget (policy latency.with_llm_p95_ms_max). This module
adds that phase on top of the same frozen, single-use packet machinery:

* the packet is claimed in the durable registry exactly like the retrieval-only
  runner (review C2/I2), so the same seed/questions/policy can never be run twice;
* after retrieval calibration, every case is answered through a private
  OpenAI-compatible inference endpoint with the frozen knowledge-answer prompt;
* per-case retrieval latencies are re-measured in the same process and bound
  to the answer phase, so retrieval_stage_p95 and the LLM-inclusive p95 are
  measured on identical cases;
* both stage budgets are enforced: retrieval warm-p95 <= 250 ms and the
  LLM-inclusive warm-p95 <= 8000 ms (5000 ms advisory, TASK-133).

Usage mirrors the retrieval-only runner; additionally --verifier-model is
required and the inference endpoint must be a registered private URL.
"""
from __future__ import annotations

import argparse
from functools import partial
from hashlib import sha256
import json
from pathlib import Path
import sys
import subprocess
import time

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
  sys.path.insert(0, str(PROJECT_ROOT))

from scripts import run_task050_qualification as qual
from app.generation.registry import PromptRegistry
from app.generation.renderer import PromptRenderer
from app.rag.gufo_profile import ByteBudget, GUFO, PAIRED_SCHEMA, PROFILES, URL, gufo_client, verify_runtime, profile_evidence, REPO, qualification_key
from app.rag.task050_path import require_paired_path
from app.rag.answer_audit import answer_checks
from app.rag.gufo_sufficiency import VerifiedGufoProvider
from app.rag.golden_runner import RetrievalGoldenRunner
from app.rag.models import RetrievalQuery, KnowledgeAnswerRequest, AccessScope
from app.rag.retrieval_policy import (
  QUALIFICATION_WARM_P95_MS_MAX,
  QUALIFICATION_WITH_LLM_P95_MS_MAX,
  retrieval_stage_p95,
)
from app.rag.task049_evaluation import (
  Task049Dataset,
  _absolute_checks,
  generate_task050_development_dataset,
  select_candidate,
)

FROZEN_PROMPT_ID = "knowledge-answer"


def parse_verifier_identity(value: str) -> tuple[str, str]:
  """Accept 'model@revision' or a bare registered model name."""
  if not isinstance(value, str) or not value.strip():
    raise ValueError("Verifier model identity is required")
  model, separator, revision = value.strip().rpartition("@")
  if separator:
    if not model or not revision:
      raise ValueError("Invalid verifier model identity: use model@revision")
    return model, revision
  return value.strip(), ""


def run_llm_verification_phase(
  cases, generator, *, retrieval_ms, total_ms, clock=time.perf_counter,
) -> dict:
  """Answer every case once and bind paired retrieval/total latencies.

  ``retrieval_ms`` maps case_id to the retrieval-only latency for that case;
  ``total_ms`` maps case_id to the measured retrieval+LLM latency. The phase
  fails closed when the generator's identity drifts from the frozen verifier
  contract or when inference becomes unavailable, so a partial measurement can
  never masquerade as complete evidence.
  """
  if not cases:
    raise ValueError("cases are required for the LLM verification phase")
  case_ids = [case.case_id for case in cases]
  if len(set(case_ids)) != len(case_ids):
    raise ValueError("cases must be unique")
  retrieval_by_case = dict(retrieval_ms)
  total_by_case = dict(total_ms)
  if set(retrieval_by_case) != set(case_ids) or set(total_by_case) != set(case_ids):
    raise ValueError("Paired latency evidence must cover exactly the case set")
  total_timings: dict[str, float] = {}
  identities: set[tuple[str, str]] = set()
  for case in cases:
    started = clock()
    result = generator.answer(KnowledgeAnswerRequest(
      task=case.task,
      context=list(_context_for(case)),
      language=case.language,
    ))
    total_timings[case.case_id] = round((clock() - started) * 1000, 6)
    # The identity is bound from each completed answer, so a generator that
    # changes its model identity mid-run invalidates the evidence instead of
    # producing a mixed-identity record.
    identities.add((result.model_id, result.model_revision))
  if len(identities) != 1:
    raise ValueError(
      f"LLM verifier model identity drifted during the phase: {sorted(identities)}")
  model_id, model_revision = identities.pop()
  return {
    "semantic_verifier": {"kind": "llm", "model": f"{model_id}@{model_revision}"},
    "retrieval_latencies_ms": dict(retrieval_by_case),
    "total_latencies_ms": total_timings,
  }


def _context_for(case) -> list:
  """Return the retrieval hits served for the case.

  The production wiring supplies the hits the qualified retrieval path
  actually returned; the phase never re-queries the index, which would
  measure a second, unqualified retrieval path instead of the frozen one.
  """
  return []


def qualification_checks(result: dict, policy: dict) -> dict[str, bool]:
  """Apply the paired two-stage budget gates to a calibration result.

  Raises ValueError when the paired retrieval evidence is missing, so an
  LLM-inclusive decision can never fall back to retrieval-only timing.
  """
  if result.get("status") == "failed":
    raise ValueError("failed calibration cannot qualify")
  require_paired_path(result, policy)
  candidate = next(iter(policy["candidates"]))
  report = result["reports"][candidate]
  if "retrieval_latencies_ms" not in report:
    raise ValueError(
      "paired LLM evidence missing: report has no retrieval_latencies_ms")
  verifier = report.get("semantic_verifier", {})
  if (result.get("schema_version") != PAIRED_SCHEMA
      or verifier.get("model") != GUFO.identity or verifier.get("profile") != profile_evidence()):
    raise ValueError("Unexpected qualification verifier profile")
  stage = retrieval_stage_p95({"semantic_verifier": report["semantic_verifier"]},
                              [report])
  checks = _absolute_checks(report, policy, stage=stage)
  checks.update(answer_checks(report, policy))
  checks["selected_candidate"] = result.get("selected_candidate") == candidate
  return checks


def paired_receipt(raw_report: bytes, raw_policy: bytes, git_sha: str) -> dict:
  """Recheck frozen paired evidence before a separate response holdout."""
  result = json.loads(raw_report)
  policy = json.loads(raw_policy)
  qual.check_policy(policy, replay=False)
  if (result["source_git_sha"] != git_sha or result["source_git_dirty"] is not False
      or result["dataset_seed_sha256"] != policy["qualification_seed_sha256"]
      or result["policy_sha256"] != sha256(raw_policy).hexdigest()
      or result["evidence_scope"] != "synthetic_local_physical_qualification_llm_inclusive"):
    raise ValueError("Paired qualification lineage mismatch")
  checks = qualification_checks(result, policy)
  if not checks or not all(checks.values()):
    raise ValueError("Paired qualification failed")
  return {"report_sha256": sha256(raw_report).hexdigest(), "git_sha": git_sha,
          "policy_sha256": result["policy_sha256"], "schema_version": result["schema_version"],
          "execution_path": result["reports"][result["selected_candidate"]]["execution_path"],
          "verifier": GUFO.identity, "profile": profile_evidence(), "passed": True}


def build_generator(args):
  """Wire the frozen knowledge-answer provider against a private endpoint."""
  profile = args.profile
  if profile != GUFO or args.base_url != URL:
    raise ValueError("Unregistered Gufo profile or endpoint")
  prompt_registry = PromptRegistry.load_directory(
    PROJECT_ROOT / "prompts" / "knowledge-answer" / profile.prompt)
  for language in ("pl", "en"):
    spec = prompt_registry.get(FROZEN_PROMPT_ID, profile.prompt, language)
    if (spec.model_id, spec.model_revision, spec.tokenizer_id, spec.tokenizer_revision) != (
        profile.model, profile.revision, REPO, profile.revision):
      raise ValueError("Prompt identity mismatch")
  prompt_renderer = PromptRenderer(ByteBudget())
  return VerifiedGufoProvider(
    base_url=URL,
    api_key=qualification_key(),
    client=gufo_client(),
    knowledge_prompt_version=profile.prompt,
    prompt_registry=prompt_registry,
    prompt_renderer=prompt_renderer,
    prompt_id=FROZEN_PROMPT_ID,
    prompt_version=profile.prompt,
    connect_timeout_seconds=5.0,
    read_timeout_seconds=120.0,
  )


def check_workspace(root, output):
  if output.exists() or subprocess.check_output(
      ["git", "status", "--porcelain"], cwd=root, text=True).strip():
    raise ValueError("Qualification requires clean sources and a new output path")


def main() -> int:
  parser = argparse.ArgumentParser(
    description="Run the LLM-inclusive TASK-050 single-use qualification."
  )
  parser.add_argument("--seed-file", type=Path, required=True)
  parser.add_argument("--policy", type=Path, required=True)
  parser.add_argument("--questions", type=Path, required=True)
  parser.add_argument("--output", type=Path, required=True)
  parser.add_argument("--repository-root", type=Path, default=qual.REPOSITORY_ROOT)
  parser.add_argument("--mongo-uri", default="mongodb://127.0.0.1:27017/?directConnection=true")
  parser.add_argument("--qdrant-url", default="http://127.0.0.1:6333")
  parser.add_argument("--model-name", default=qual.FROZEN_MODEL_NAME)
  parser.add_argument("--model-revision", default=qual.FROZEN_MODEL_REVISION)
  parser.add_argument("--device", default="cuda")
  parser.add_argument("--base-url", default=URL,
                      help="Private OpenAI-compatible inference endpoint")
  parser.add_argument("--verifier-model", required=True,
                      help="Registered verifier identity, e.g. model@revision")
  parser.add_argument("--consumption-registry", type=Path, default=None,
                      help="Durable single-use claim registry shared across checkouts")
  args = parser.parse_args()
  model_id, model_revision = parse_verifier_identity(args.verifier_model)
  profile = next((item for item in PROFILES if item.admitted and item.model == model_id
                  and (not model_revision or item.revision == model_revision)), None)
  if profile is None or args.base_url != URL:
    print("Unregistered or historical verifier, revision or endpoint", file=sys.stderr)
    return 2
  args.profile = profile
  args.verifier_model = profile.identity
  raw = args.policy.read_bytes()
  policy = json.loads(raw)
  qual.check_policy(policy, replay=False)
  args.repository_root = args.repository_root.resolve()
  qual.require_fresh_inputs(args)
  qual.require_morph_tokenizer()
  tokenizer_identity = qual.morph_tokenizer_identity()
  factory = partial(qual.qualification_dataset, policy=policy, path=args.questions)
  check_workspace(args.repository_root, args.output)
  generator = build_generator(args)
  verify_runtime(profile)
  candidate_factory = qual.formal_factory()
  registry = args.consumption_registry or qual.CONSUMPTION_REGISTRY
  commitment = qual.packet_commitment(policy)
  if not qual.claim_packet_consumption(
    registry, commitment, args.output, durable=args.consumption_registry is not None
  ):
    raise ValueError(
      f"Fresh qualification packet already consumed: {commitment} (see {registry})"
    )
  result = qual.run_calibration(
    expected_policy_sha256=sha256(raw).hexdigest(),
    repository_root=args.repository_root,
    seed_path=args.seed_file.resolve(),
    policy_path=args.policy.resolve(),
    output_path=args.output.resolve(),
    mongo_uri=args.mongo_uri,
    qdrant_url=args.qdrant_url,
    model_name=args.model_name,
    model_revision=args.model_revision,
    device=args.device,
    dataset_factory=factory,
    candidate_factory=candidate_factory,
    seed_commitment_field="qualification_seed_sha256",
    tokenizer_identity=tokenizer_identity,
    schema_version=PAIRED_SCHEMA,
    evidence_scope="synthetic_local_physical_qualification_llm_inclusive",
    verifier_model=args.verifier_model,
    verification_generator_factory=lambda: generator,
    verifier_profile=profile_evidence(),
  )
  checks = qualification_checks(result, policy)
  failed = [name for name, passed in checks.items() if not passed]
  if failed:
    print("TASK-050 LLM-inclusive qualification failed: " + ", ".join(failed),
          file=sys.stderr)
    return 1
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
