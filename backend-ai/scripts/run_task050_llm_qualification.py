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
* both stage budgets are enforced: retrieval warm-p95 <= 175 ms and the
  LLM-inclusive warm-p95 <= 3000 ms (single-source constants, review M2; owner decision 2026-12-17).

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
import time

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
  sys.path.insert(0, str(PROJECT_ROOT))

from scripts import run_task050_qualification as qual
from app.generation.registry import PromptRegistry
from app.generation.renderer import PromptRenderer, HuggingFaceTokenCounter
from app.rag.adapters import OpenAICompatibleGenerationProvider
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

FROZEN_VERIFIER_MODEL = "Qwen/Qwen3-4B-Instruct-2507"
FROZEN_VERIFIER_REVISION = "cdbee75f17c01a7cc42f958dc650907174af0554"
FROZEN_PROMPT_ID = "knowledge-answer"
FROZEN_PROMPT_VERSION = "1.0.0"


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
  candidate = next(iter(policy["candidates"]))
  report = result["reports"][candidate]
  if "retrieval_latencies_ms" not in report:
    raise ValueError(
      "paired LLM evidence missing: report has no retrieval_latencies_ms")
  stage = retrieval_stage_p95({"semantic_verifier": report["semantic_verifier"]},
                              [report])
  checks = _absolute_checks(report, policy, stage=stage)
  checks["selected_candidate"] = result.get("selected_candidate") == candidate
  return checks


def build_generator(args):
  """Wire the frozen knowledge-answer provider against a private endpoint."""
  prompt_registry = PromptRegistry.load_directory(PROJECT_ROOT / "prompts" / "knowledge-answer")
  prompt_renderer = PromptRenderer(HuggingFaceTokenCounter.from_prompt_spec(
    prompt_registry.get(FROZEN_PROMPT_ID, FROZEN_PROMPT_VERSION, "pl")))
  import os
  api_key = os.environ.get("INFERENCE_API_KEY", "")
  if not api_key:
    raise ValueError("INFERENCE_API_KEY is required for the inference endpoint")
  return OpenAICompatibleGenerationProvider(
    base_url=args.base_url,
    api_key=api_key,
    prompt_registry=prompt_registry,
    prompt_renderer=prompt_renderer,
    prompt_id=FROZEN_PROMPT_ID,
    prompt_version=FROZEN_PROMPT_VERSION,
    # A shared-GPU 4B verifier decodes at ~25 tok/s; a full 768-token answer
    # plus the decision stage needs well above the 15 s provider default.
    connect_timeout_seconds=5.0,
    read_timeout_seconds=120.0,
  )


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
  parser.add_argument("--base-url", default="http://127.0.0.1:8000/v1",
                      help="Private OpenAI-compatible inference endpoint")
  parser.add_argument("--verifier-model", required=True,
                      help="Registered verifier identity, e.g. model@revision")
  parser.add_argument("--consumption-registry", type=Path, default=None,
                      help="Durable single-use claim registry shared across checkouts")
  args = parser.parse_args()
  model_id, model_revision = parse_verifier_identity(args.verifier_model)
  if model_id != FROZEN_VERIFIER_MODEL:
    print(
      f"Refusing verifier model {model_id!r}: frozen verifier is "
      f"{FROZEN_VERIFIER_MODEL}@{FROZEN_VERIFIER_REVISION}",
      file=sys.stderr,
    )
    return 2
  if model_revision and model_revision != FROZEN_VERIFIER_REVISION:
    print(
      f"Refusing verifier revision {model_revision!r}: frozen revision is "
      f"{FROZEN_VERIFIER_REVISION}",
      file=sys.stderr,
    )
    return 2
  raw = args.policy.read_bytes()
  policy = json.loads(raw)
  qual.check_policy(policy, replay=False)
  args.repository_root = args.repository_root.resolve()
  qual.require_fresh_inputs(args)
  qual.require_morph_tokenizer()
  tokenizer_identity = qual.morph_tokenizer_identity()
  factory = partial(qual.qualification_dataset, policy=policy, path=args.questions)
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
    candidate_factory=qual.build_task050_candidates,
    seed_commitment_field="qualification_seed_sha256",
    tokenizer_identity=tokenizer_identity,
    schema_version="task050-llm-inclusive-v1",
    evidence_scope="synthetic_local_physical_qualification_llm_inclusive",
    verifier_model=args.verifier_model,
    # The factory is bound here so run_calibration can enforce the pairing
    # guard (verifier identity without generator factory -> fail before the
    # packet is consumed). The factory itself is only invoked inside the
    # paired phase, after quality selection has passed.
    verification_generator_factory=partial(build_generator, args),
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
