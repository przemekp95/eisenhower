#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
  sys.path.insert(0, str(PROJECT_ROOT))

from app.artifacts.registry import write_private_bytes
from app.generation.registry import PromptRegistry
from app.generation.renderer import HuggingFaceTokenCounter, PromptRenderer
from app.rag.adapters import OpenAICompatibleGenerationProvider
from app.rag.knowledge_answer_holdout import (
  KnowledgeAnswerHoldoutPolicy, run_knowledge_answer_holdout_files, _checksum,
)
from app.rag.gufo_profile import GUFO, URL, verify_runtime


def _provider(args):
  registry = PromptRegistry.load_directory(args.prompt_dir)
  reference = registry.get("knowledge-answer", "1.0.0", "en")
  renderer = PromptRenderer(HuggingFaceTokenCounter.from_prompt_spec(reference))
  return OpenAICompatibleGenerationProvider(
    base_url=args.base_url,
    allowed_hosts=tuple(args.allowed_host),
    api_key=args.api_key,
    prompt_registry=registry,
    prompt_renderer=renderer,
    prompt_id="eisenhower-classifier",
    prompt_version="1.0.0",
    knowledge_prompt_id="knowledge-answer",
    knowledge_prompt_version="1.0.0",
    connect_timeout_seconds=5.0,
    read_timeout_seconds=30.0,
    write_timeout_seconds=5.0,
    pool_timeout_seconds=2.0,
  )


def main() -> int:
  parser = argparse.ArgumentParser(
    description="Run the sealed deterministic knowledge-answer holdout once."
  )
  parser.add_argument(
    "--dataset", type=Path,
    default=PROJECT_ROOT / "evaluation" / "knowledge-answer-v1" / "holdout.jsonl",
  )
  parser.add_argument(
    "--policy", type=Path,
    default=PROJECT_ROOT / "evaluation" / "knowledge-answer-v1" / "policy.json",
  )
  parser.add_argument(
    "--prompt-dir", type=Path, default=PROJECT_ROOT / "prompts",
  )
  parser.add_argument("--output", type=Path, required=True)
  parser.add_argument("--candidate-id", required=True)
  parser.add_argument("--git-sha", required=True)
  parser.add_argument(
    "--base-url", default=os.environ.get("INFERENCE_BASE_URL", "http://127.0.0.1:8000/v1")
  )
  parser.add_argument("--api-key", default=os.environ.get("INFERENCE_API_KEY", ""))
  parser.add_argument("--allowed-host", action="append", default=[])
  parser.add_argument("--evidence-level", default="physical_local_amd_runtime_holdout")
  parser.add_argument("--paired-report", type=Path)
  parser.add_argument("--paired-policy", type=Path)
  args = parser.parse_args()
  try:
    policy = KnowledgeAnswerHoldoutPolicy.model_validate_json(args.policy.read_bytes())
    receipt = None
    if policy.expected_model_id == GUFO.model or policy.expected_prompt_version == GUFO.prompt:
      from scripts.run_task050_llm_qualification import build_generator, paired_receipt, check_workspace
      if not args.paired_report or not args.paired_policy or args.base_url != URL:
        parser.error("Gufo requires paired report, paired policy and its fixed loopback URL")
      if (policy.expected_model_id, policy.expected_model_revision, policy.expected_prompt_version,
          policy.expected_prompt_id, policy.expected_schema_version) != (
            GUFO.model, GUFO.revision, GUFO.prompt, "knowledge-answer", "2.0.0"):
        raise ValueError("Gufo holdout policy mismatch")
      check_workspace(PROJECT_ROOT.parent, args.output)
      import subprocess
      head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=PROJECT_ROOT, text=True).strip()
      if head != args.git_sha:
        raise ValueError("Gufo holdout Git mismatch")
      receipt = paired_receipt(args.paired_report.read_bytes(), args.paired_policy.read_bytes(), head)
      args.profile = GUFO
      generator = build_generator(args)
      verify_runtime(GUFO)
    else:
      if args.paired_report or args.paired_policy or policy.expected_prompt_version != "1.0.0":
        raise ValueError("Unregistered holdout profile")
      if not args.api_key:
        parser.error("--api-key or INFERENCE_API_KEY is required")
      generator = _provider(args)
    report = run_knowledge_answer_holdout_files(
      args.dataset,
      args.policy,
      generator=generator,
      candidate_id=args.candidate_id,
      evidence_level=args.evidence_level,
      git_sha=args.git_sha,
    )
    if receipt is not None:
      del report["report_checksum"]
      report["paired_qualification"] = receipt
      report["report_checksum"] = _checksum(report)
    write_private_bytes(
      args.output,
      (json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode(),
    )
  except (OSError, ValueError, json.JSONDecodeError) as issue:
    print(f"knowledge-answer-holdout-blocked: {issue}", file=sys.stderr)
    return 2
  print(json.dumps({
    "status": report["status"],
    "cases": report["metrics"]["cases"],
    "passed": report["metrics"]["passed"],
    "failed_gates": report["failed_gates"],
    "report_checksum": report["report_checksum"],
  }, sort_keys=True))
  return 0 if report["status"] == "green" else 2


if __name__ == "__main__":
  raise SystemExit(main())
