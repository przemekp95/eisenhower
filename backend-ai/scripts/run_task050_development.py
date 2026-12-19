#!/usr/bin/env python3
from __future__ import annotations

import argparse
from dataclasses import replace
import json
from hashlib import sha256
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
  sys.path.insert(0, str(PROJECT_ROOT))

from scripts.run_task049_calibration import REPOSITORY_ROOT, run_calibration
from scripts.run_task050_qualification import formal_factory
from app.rag.models import KnowledgeAnswerRequest, RetrievalHit
from app.rag.task049_evaluation import (
  generate_task050_development_dataset, freeze_qualification_packet,
)


def challenge_dataset(seed):
  """Swap wording by concept, keeping document and case identities fixed."""
  path = PROJECT_ROOT / "evaluation/retrieval-task050-v1/development-contrast.json"
  rows = freeze_qualification_packet(seed, json.loads(path.read_text(encoding="utf-8")))
  tasks = {row["case_id"]: row["task"] for row in rows}
  base = generate_task050_development_dataset(seed)
  return replace(base, cases=tuple(
    case.model_copy(update={"task": tasks.get(case.case_id, case.task)}) for case in base.cases))


def missing_evidence_requests(seed):
  """Development only. Remove each fact from an otherwise complete reference context."""
  dataset = challenge_dataset(seed)
  documents = {doc.document_id: doc for doc in dataset.documents}
  for case in dataset.cases:
    for missing in case.relevant_document_ids:
      context = []
      for key in case.relevant_document_ids:
        if key == missing:
          continue
        doc = documents[key]
        context.append(RetrievalHit(
          chunk_id=key, document_id=key, title=doc.title, text=doc.text, score=1,
          tenant_id=doc.tenant_id, project_id=doc.project_id, source_uri="dev://contrast",
          embedding_version="development", content_version="task049-v1:" + sha256(doc.text.encode()).hexdigest()))
      yield KnowledgeAnswerRequest(task=case.task, context=context, language=case.language)


def main() -> int:
  parser = argparse.ArgumentParser(
    description="Run the exact-SHA TASK-050 development-only confidence candidate."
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
  parser.add_argument("--challenge", action="store_true")
  args = parser.parse_args()
  run_calibration(
    repository_root=args.repository_root.resolve(),
    seed_path=args.seed_file.resolve(),
    policy_path=args.policy.resolve(),
    output_path=args.output.resolve(),
    mongo_uri=args.mongo_uri,
    qdrant_url=args.qdrant_url,
    model_name=args.model_name,
    model_revision=args.model_revision,
    device=args.device,
    dataset_factory=challenge_dataset if args.challenge else generate_task050_development_dataset,
    candidate_factory=formal_factory(),
    seed_commitment_field="development_seed_sha256",
    schema_version="task050-development-v1",
    evidence_scope="synthetic_local_physical_development_only",
  )
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
