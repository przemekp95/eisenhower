#!/usr/bin/env python3
from __future__ import annotations

import argparse
from hashlib import sha256
from importlib.metadata import version
import json
from math import ceil
import os
from pathlib import Path
import resource
import subprocess
import sys
from tempfile import NamedTemporaryFile
from time import perf_counter
from uuid import uuid4

import httpx
from pymongo import MongoClient
from qdrant_client import QdrantClient, models as qmodels

PROJECT_ROOT = Path(__file__).resolve().parents[1]
REPOSITORY_ROOT = PROJECT_ROOT.parent
if str(PROJECT_ROOT) not in sys.path:
  sys.path.insert(0, str(PROJECT_ROOT))

from app.rag.adapters import SentenceTransformerEmbeddingProvider
from app.rag.canonical import CanonicalIngestionApplication, CanonicalRetriever
from app.rag.collections import QdrantCollectionManager
from app.rag.errors import InvalidGenerationOutput
from app.rag.golden_runner import RetrievalGoldenRunner
from app.rag.llm_verification import apply_paired_evidence, pair_retrieval_and_answer
from app.rag.hybrid import CanonicalBm25Retriever
from app.rag.identifiers import identifiers
from app.rag.llamaindex_engine import LlamaIndexChunkingEngine
from app.rag.mongo_document_store import MongoCanonicalDocumentStore
from app.rag.qdrant_llamaindex import LlamaIndexQdrantProjection
from app.rag.retrieval_policy import decision_counts
from app.rag.task049_evaluation import (
  _absolute_checks,
  assert_no_query_overlap,
  build_candidates,
  confidence_features,
  generate_dataset,
  seed_commitment,
  serialize_cases,
  serialize_documents,
  select_candidate,
)
from app.rag.task050_path import TOP_K, runtime_path
from app.rag.models import AccessScope, RetrievalQuery


def _delete_collection(client: QdrantClient, manager: QdrantCollectionManager, name: str) -> None:
  aliases = {item.alias_name for item in client.get_aliases().aliases}
  if manager.alias in aliases:
    client.update_collection_aliases(change_aliases_operations=[
      qmodels.DeleteAliasOperation(delete_alias=qmodels.DeleteAlias(alias_name=manager.alias))
    ])
  if client.collection_exists(name):
    client.delete_collection(collection_name=name)


def _read_seed(path: Path) -> bytes:
  if path.stat().st_mode & 0o077:
    raise ValueError("TASK-049 seed file must have mode 0600")
  try:
    seed = bytes.fromhex(path.read_text(encoding="utf-8").strip())
  except ValueError as error:
    raise ValueError("TASK-049 seed file must contain hexadecimal bytes") from error
  seed_commitment(seed)
  return seed


def _paired_p95(values) -> float:
  """Nearest-rank p95, matching retrieval_stage_p95's convention."""
  ordered = sorted(values)
  return ordered[ceil(.95 * len(ordered)) - 1]


def _record_rejected_pairing(
  path: Path, error: InvalidGenerationOutput, git_sha: str, policy_digest: str,
) -> None:
  """Publish restricted diagnostics, never a selectable qualification report."""
  detail = error.detail or {}
  failure = {
    "reason": "invalid_generation_output",
    "attempts": detail.get("attempts"),
    "case_ids": detail.get("case_ids", []),
  }
  if detail.get("reverse_case_ids"):
    failure["reverse_case_ids"] = detail["reverse_case_ids"]
  # Provider strings are untrusted. Only the first error has this metadata.
  if detail.get("stage") in ("decision", "grounded_answer"):
    failure["first_stage"] = detail["stage"]
  if detail.get("finish_reason") in ("stop", "length", "content_filter"):
    failure["first_finish_reason"] = detail["finish_reason"]
  diagnostic = {
    "schema_version": "task050-pairing-failure-v1",
    "status": "failed",
    "selected_candidate": None,
    "source_git_sha": git_sha,
    "policy_sha256": policy_digest,
    "failure": failure,
    "retrieval_latencies_ms": detail.get("retrieval_latencies_ms", {}),
    "total_latencies_ms": detail.get("total_latencies_ms", {}),
  }
  _publish_failure(path, diagnostic)


def _query_counts(rows, details):
  structured = {item["case_id"]: item["structured"] for item in details}
  counts = {}
  for label, flag in (("identifier", True), ("free_text", False)):
    group = [row for row in rows if structured[row["case_id"]] is flag]
    counts[label] = {
      "negative": sum(row["expected_no_answer"] for row in group),
      "false_accepts": sum(row["expected_no_answer"] and not row["actual_no_answer"] for row in group),
      "false_refusals": sum(not row["expected_no_answer"] and row["actual_no_answer"] for row in group),
    }
  return counts


def record_selection_failure(path, report, policy, git_sha, policy_digest, details=None):
  checks = _absolute_checks(report, policy)
  _publish_failure(path, {
    "schema_version": "task050-selection-failure-v1", "status": "failed",
    "selected_candidate": None, "source_git_sha": git_sha, "policy_sha256": policy_digest,
    "counts": decision_counts(report),
    **({"by_query_type": _query_counts(report["cases"], details)} if details is not None else {}),
    "failed_gates": sorted(key for key, passed in checks.items() if not passed),
  })


def _publish_failure(path, diagnostic):
  path.parent.mkdir(parents=True, exist_ok=True)
  # Link a complete 0600 file without replacing a concurrent writer.
  with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent) as temp:
    json.dump(diagnostic, temp, sort_keys=True, allow_nan=False)
    temp.flush()
    os.fsync(temp.fileno())
    os.link(temp.name, path)


def run_calibration(
  *,
  repository_root: Path,
  seed_path: Path,
  policy_path: Path,
  output_path: Path,
  mongo_uri: str,
  qdrant_url: str,
  model_name: str,
  model_revision: str,
  device: str,
  expected_policy_sha256: str | None = None,
  dataset_factory=None,
  candidate_factory=None,
  seed_commitment_field: str = "calibration_seed_sha256",
  tokenizer_identity: dict | None = None,
  schema_version: str = "task049-calibration-v1",
  evidence_scope: str = "synthetic_local_physical_candidate_calibration",
  verifier_model: str | None = None,
  verifier_profile: dict | None = None,
  verification_generator_factory=None,
) -> dict:
  # The LLM-inclusive path binds a frozen verifier identity to a generator
  # factory; one without the other cannot produce paired evidence and must
  # fail before any packet-consuming work starts.
  if (verifier_model is None) != (verification_generator_factory is None):
    raise ValueError(
      "LLM-inclusive calibration requires both a verifier identity and a "
      "generator factory"
    )
  raw_policy = policy_path.read_bytes()
  policy_digest = sha256(raw_policy).hexdigest()
  if expected_policy_sha256 is not None and policy_digest != expected_policy_sha256:
    raise ValueError("Unexpected calibration policy digest")
  policy = json.loads(raw_policy)
  seed = _read_seed(seed_path)
  if seed_commitment(seed) != policy[seed_commitment_field]:
    raise ValueError("TASK-049 calibration seed commitment mismatch")
  dataset = (
    dataset_factory(seed)
    if dataset_factory is not None
    else generate_dataset(seed, split="calibration")
  )
  prior_paths = [
    repository_root / "backend-ai" / "evaluation" / "retrieval-v1" / name
    for name in ("review-candidate-v1.jsonl", "review-candidate-v2.jsonl", "review-candidate-v3.jsonl")
  ]
  assert_no_query_overlap(dataset.cases, prior_paths)
  git_sha = subprocess.check_output(
    ["git", "rev-parse", "HEAD"], cwd=repository_root, text=True,
  ).strip()
  if subprocess.check_output(
    ["git", "status", "--porcelain"], cwd=repository_root, text=True,
  ).strip():
    raise ValueError("TASK-049 calibration requires a clean exact-SHA repository")
  if output_path.exists():
    raise ValueError("TASK-049 calibration output already exists")

  os.environ.setdefault("HF_HUB_OFFLINE", "1")
  os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
  model_started = perf_counter()
  embedding = SentenceTransformerEmbeddingProvider(
    model_name,
    revision=model_revision,
    version="bge-m3-v1",
    device=device,
  )
  model_load_seconds = perf_counter() - model_started
  suffix = uuid4().hex
  database_name = f"eisenhower_task049_calibration_{suffix}"
  collection_name = f"task049_calibration_{suffix}"
  alias = f"task049_calibration_active_{suffix}"
  mongo = MongoClient(mongo_uri, serverSelectionTimeoutMS=3_000)
  qdrant = QdrantClient(url=qdrant_url, timeout=20)
  manager = QdrantCollectionManager(
    qdrant, alias=alias, vector_size=len(embedding.embed(["dimension probe"])[0]),
  )
  cleanup = {"mongo_database_dropped": False, "qdrant_collection_deleted": False}
  mongo_ready = False
  collection_created = False
  result = None
  started = perf_counter()
  try:
    if mongo.admin.command("ping")["ok"] != 1.0:
      raise RuntimeError("isolated MongoDB is unavailable")
    mongo_ready = True
    qdrant_server = httpx.get(f"{qdrant_url.rstrip('/')}/", timeout=5).raise_for_status().json()
    manager.ensure_active(collection_name)
    collection_created = True
    store = MongoCanonicalDocumentStore(mongo[database_name].rag_documents)
    projection = LlamaIndexQdrantProjection(
      qdrant,
      embedding,
      collection_name=alias,
    )
    chunking_engine = LlamaIndexChunkingEngine(
      chunk_size=256,
      chunk_overlap=32,
      pipeline_version="llama-sentence-256-32-v1",
    )
    ingestion = CanonicalIngestionApplication(
      embedding,
      store,
      projection,
      chunking_engine,
    )
    ingestion_result = ingestion.ingest(list(dataset.documents))
    if ingestion_result["accepted"] != len(dataset.documents) or ingestion_result["pending"] != 0:
      raise RuntimeError("TASK-049 synthetic corpus did not reach both stores")
    dense = CanonicalRetriever(
      projection,
      store,
      embedding_version=embedding.version,
      chunking_engine=chunking_engine,
    )
    lexical = CanonicalBm25Retriever(
      store,
      embedding_version=embedding.version,
      chunking_engine=chunking_engine,
      title_weight=2.0,
      text_weight=1.0,
    )
    candidates, configurations = (
      candidate_factory(dense, lexical)
      if candidate_factory is not None
      else build_candidates(dense, lexical)
    )
    expected_configurations = policy["candidates"]
    if configurations != expected_configurations:
      raise ValueError("TASK-049 candidate configuration drifted from policy")
    paths = {}
    if schema_version.startswith("task050-") and schema_version != "task050-replay-v1":
      paths = {name: runtime_path(name, obj, model_name, model_revision, TOP_K)
               for name, obj in candidates.items()}
    confidence_diagnostics = []
    for case in dataset.cases:
      query = RetrievalQuery(
        text=case.task,
        scope=AccessScope(
          tenant_id=case.tenant_id,
          user_id=case.user_id,
          project_ids=case.project_ids,
          roles=case.roles,
        ),
        project_id=case.query_project_id,
        limit=20,
        score_threshold=-1.0,
      )
      dense_hits = dense.retrieve(query)
      lexical_hits = lexical.retrieve(query)
      confidence_diagnostics.append({
        "case_id": case.case_id,
        "language": case.language,
        "answerability": case.answerability,
        "category": next(
          tag.removeprefix("category:")
          for tag in case.tags
          if tag.startswith("category:")
        ),
        "relevant_document_ids": case.relevant_document_ids,
        "dense_document_ids": [hit.document_id for hit in dense_hits],
        "lexical_document_ids": [hit.document_id for hit in lexical_hits],
        **confidence_features(
          [(hit.document_id, hit.score) for hit in dense_hits],
          [(hit.document_id, hit.score) for hit in lexical_hits],
        ),
      })
    reports = {
      candidate_id: RetrievalGoldenRunner(candidate).run(list(dataset.cases), k=TOP_K)
      for candidate_id, candidate in candidates.items()
    }
    for name, path in paths.items():
      reports[name]["execution_path"] = path
    try:
      selected_candidate = select_candidate(reports, policy)
      selection_error = None
    except ValueError as error:
      selected_candidate = None
      selection_error = str(error)
    if verification_generator_factory is not None:
      # Selection already applied the retrieval-layer budget. The paired
      # phase then measures the LLM-inclusive stage on the selected
      # candidate only, so the report's p95 becomes the paired total and
      # both stage budgets are checked on identical evidence.
      if selected_candidate is None:
        if policy.get("schema_version") == "task050-policy-v4" and len(reports) == 1:
          details = [{"case_id": c.case_id, "structured": bool(identifiers(c.task))} for c in dataset.cases]
          record_selection_failure(output_path, next(iter(reports.values())), policy, git_sha, policy_digest, details)
        raise ValueError(
          "LLM-inclusive calibration requires a candidate passing quality "
          f"gates: {selection_error}"
        )
      generator = verification_generator_factory()
      try:
        paired = pair_retrieval_and_answer(
          list(dataset.cases), candidates[selected_candidate], generator, k=TOP_K,
          audit_answers=verifier_profile is not None,
        )
      except InvalidGenerationOutput as error:
        try:
          _record_rejected_pairing(output_path, error, git_sha, policy_digest)
        except (OSError, ValueError, TypeError) as write_error:
          raise error from write_error
        raise
      if paired["semantic_verifier"]["model"] != verifier_model:
        raise ValueError("Paired model differs from declared verifier identity")
      if verifier_profile is not None:
        paired["semantic_verifier"]["profile"] = verifier_profile
      selected_report = reports[selected_candidate]
      if selected_candidate in paths and verifier_profile is not None:
        paths[selected_candidate]["answer"] = paired.pop("answer_path")
      apply_paired_evidence(selected_report, paired)
      selected_report["metrics"]["latency_ms"]["p95"] = _paired_p95(
        paired["total_latencies_ms"].values())
      selected_report["mode"] = "retrieval_plus_llm"
    result = {
      "schema_version": schema_version,
      "evidence_scope": evidence_scope,
      "dataset_version": dataset.cases[0].dataset_version,
      "dataset_seed_sha256": seed_commitment(seed),
      "dataset_cases_sha256": sha256(serialize_cases(dataset.cases).encode("utf-8")).hexdigest(),
      "dataset_documents_sha256": sha256(
        serialize_documents(dataset.documents).encode("utf-8")
      ).hexdigest(),
      "policy_sha256": policy_digest,
      "source_git_sha": git_sha,
      "source_git_dirty": False,
      "model": {
        "id": model_name,
        "revision": model_revision,
        "embedding_version": embedding.version,
        "device": device,
      },
      "runtime": {
        "qdrant_server_version": qdrant_server["version"],
        "qdrant_client_version": version("qdrant-client"),
        "pymongo_version": version("pymongo"),
        "model_load_seconds": round(model_load_seconds, 6),
        "process_peak_rss_mib": round(
          resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024,
          3,
        ),
      },
      "tokenizer_identity": tokenizer_identity,
      "configurations": configurations,
      "confidence_diagnostics": confidence_diagnostics,
      "reports": reports,
      "selected_candidate": selected_candidate,
      "selection_error": selection_error,
      "total_seconds_before_cleanup": round(perf_counter() - started, 6),
      "cleanup": cleanup,
    }
  finally:
    if mongo_ready:
      mongo.drop_database(database_name)
      cleanup["mongo_database_dropped"] = True
    if collection_created:
      _delete_collection(qdrant, manager, collection_name)
      cleanup["qdrant_collection_deleted"] = True
    qdrant.close()
    mongo.close()
  if result is None or not all(cleanup.values()):
    raise RuntimeError("TASK-049 calibration did not finish with verified cleanup")
  output_path.parent.mkdir(parents=True, exist_ok=True)
  with output_path.open("x", encoding="utf-8") as output:
    json.dump(result, output, ensure_ascii=False, indent=2, sort_keys=True)
    output.write("\n")
  return result


def main() -> int:
  parser = argparse.ArgumentParser(description="Run exact-SHA TASK-049 BGE-M3 calibration.")
  parser.add_argument("--seed-file", type=Path, required=True)
  parser.add_argument("--policy", type=Path, required=True)
  parser.add_argument("--output", type=Path, required=True)
  parser.add_argument("--repository-root", type=Path, default=REPOSITORY_ROOT)
  parser.add_argument("--mongo-uri", default="mongodb://127.0.0.1:27017/?directConnection=true")
  parser.add_argument("--qdrant-url", default="http://127.0.0.1:6333")
  parser.add_argument("--model-name", default="BAAI/bge-m3")
  parser.add_argument("--model-revision", default="5617a9f61b028005a4858fdac845db406aefb181")
  parser.add_argument("--device", default="cuda")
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
  )
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
