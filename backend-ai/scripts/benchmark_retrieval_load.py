#!/usr/bin/env python3
"""Review finding I1: controlled, repeatable benchmark of the retrieval layer.

The 175 ms gate raise rested on the hypothesis that runs v13-v15 failed only
because of host memory pressure. That hypothesis was never proven: 4/6
diagnostic repeats exceeded even 175 ms. This benchmark measures the exact
retrieval layer the formal runner measures (RetrievalGoldenRunner latency per
case) on a development seed, with the host load state recorded alongside, so
a later promotion decision can compare controlled conditions against the
contaminated runs.

Deliberate boundaries:
  * It never touches the qualification packet machinery: no consumption
    registry, no claim, no policy gate evaluation. Running this tool can
    never consume a packet.
  * It reports the nearest-rank p95 used by the formal evidence (review I3),
    computed over every case latency.
  * Each repeat keeps its own distribution; the worst repeat is exposed
    explicitly so a quiet-host number cannot hide a contaminated one.
"""
from __future__ import annotations

import argparse
import json
import os
from math import ceil, isfinite
from pathlib import Path
import platform
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
  sys.path.insert(0, str(PROJECT_ROOT))

import subprocess
from uuid import uuid4

from app.rag.adapters import SentenceTransformerEmbeddingProvider
from app.rag.canonical import CanonicalIngestionApplication, CanonicalRetriever
from app.rag.collections import QdrantCollectionManager
from app.rag.golden_runner import RetrievalGoldenRunner
from app.rag.hybrid import CanonicalBm25Retriever
from app.rag.llamaindex_engine import LlamaIndexChunkingEngine
from app.rag.mongo_document_store import MongoCanonicalDocumentStore
from app.rag.qdrant_llamaindex import LlamaIndexQdrantProjection
from app.rag.task049_evaluation import (
  build_task050_candidates,
  generate_task050_development_dataset,
  seed_commitment,
)

RETRIEVAL_RUNNER = RetrievalGoldenRunner

SCHEMA_VERSION = "task109-retrieval-load-benchmark-v1"
FROZEN_MODEL_NAME = "BAAI/bge-m3"
FROZEN_MODEL_REVISION = "5617a9f61b028005a4858fdac845db406aefb181"


def summarize_latencies(samples: list[float]) -> dict:
  """Nearest-rank summary over every case latency, matching formal evidence."""
  if not samples:
    raise ValueError("A latency sample set is required")
  for value in samples:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value) or value < 0:
      raise ValueError("Every latency must be a finite nonnegative number")
  ordered = sorted(samples)
  return {
    "case_count": len(ordered),
    "p50": ordered[ceil(.50 * len(ordered)) - 1],
    "p95": ordered[ceil(.95 * len(ordered)) - 1],
    "max": ordered[-1],
  }


def summarize_repeats(samples_by_repeat: dict[str, list[float]]) -> dict:
  """Keep each repeat independent and expose the worst repeat explicitly."""
  if not samples_by_repeat:
    raise ValueError("At least one benchmark repeat is required")
  repeats = {name: summarize_latencies(values) for name, values in samples_by_repeat.items()}
  return {
    "repeat_count": len(repeats),
    "repeats": repeats,
    "worst_repeat_p95": max(summary["p95"] for summary in repeats.values()),
  }


def collect_host_state() -> dict:
  """Record the host conditions that made earlier runs ambiguous."""
  try:
    loadavg_1m, loadavg_5m, loadavg_15m = os.getloadavg()
  except OSError:
    loadavg_1m = loadavg_5m = loadavg_15m = float("nan")
  memory_available_mb = None
  meminfo = Path("/proc/meminfo")
  if meminfo.exists():
    for line in meminfo.read_text(encoding="utf-8").splitlines():
      if line.startswith("MemAvailable:"):
        memory_available_mb = int(line.split()[1]) // 1024
        break
  return {
    "platform": platform.platform(),
    "loadavg_1m": loadavg_1m,
    "loadavg_5m": loadavg_5m,
    "loadavg_15m": loadavg_15m,
    "memory_available_mb": memory_available_mb,
  }


def run_benchmark(
  *,
  retriever,
  cases,
  k: int = 5,
  model: dict | None = None,
  git_sha: str | None = None,
  seed_sha256: str | None = None,
) -> dict:
  """Measure the retrieval layer once over the given cases."""
  report = RETRIEVAL_RUNNER(retriever).run(list(cases), k=k)
  case_latencies_ms = [case["latency_ms"] for case in report["cases"]]
  return {
    "schema_version": SCHEMA_VERSION,
    "layer": "retrieval_only",
    "seed_sha256": seed_sha256,
    "model": model,
    "git_sha": git_sha,
    "case_count": len(case_latencies_ms),
    "case_latencies_ms": case_latencies_ms,
    "latency_ms": summarize_latencies(case_latencies_ms),
    "host": collect_host_state(),
  }


def benchmark_candidate_retrieval(
  *,
  embedding,
  store,
  projection,
  chunking_engine,
  cases,
  documents,
  model: dict | None = None,
  git_sha: str | None = None,
  seed_sha256: str | None = None,
  k: int = 5,
) -> dict:
  """Build the frozen candidate stack and measure its retrieval latency.

  Mirrors the store wiring of the formal calibration runner (ingest the
  corpus, project into Qdrant, wrap in the canonical and hybrid retrievers)
  but never consults a qualification policy or the consumption registry.
  """
  ingestion = CanonicalIngestionApplication(
    embedding, store, projection, chunking_engine,
  )
  result = ingestion.ingest(list(documents))
  if result["accepted"] != len(documents) or result["pending"] != 0:
    raise RuntimeError("benchmark corpus did not reach both stores")
  dense = CanonicalRetriever(
    projection, store, embedding_version=embedding.version, chunking_engine=chunking_engine,
  )
  candidates, configurations = build_task050_candidates(
    dense, _lexical(store, embedding, chunking_engine))
  if len(configurations) != 1:
    raise ValueError("benchmark expects exactly one qualified candidate")
  candidate, = candidates.values()
  report = run_benchmark(
    retriever=candidate, cases=cases, k=k, model=model, git_sha=git_sha,
    seed_sha256=seed_sha256,
  )
  report["candidate_configurations"] = configurations
  return report


def _lexical(store, embedding, chunking_engine):
  return CanonicalBm25Retriever(
    store, embedding_version=embedding.version, chunking_engine=chunking_engine,
    title_weight=2.0, text_weight=1.0,
  )


def _ingest_once(embedding, store, projection, chunking_engine, documents) -> None:
  """Ingest the development corpus exactly once, before the measured repeats."""
  ingestion = CanonicalIngestionApplication(embedding, store, projection, chunking_engine)
  result = ingestion.ingest(list(documents))
  if result["accepted"] != len(documents) or result["pending"] != 0:
    raise RuntimeError("benchmark corpus did not reach both stores")


def main() -> int:
  parser = argparse.ArgumentParser(
    description=(
      "Controlled retrieval-layer benchmark (TASK-109 review I1). Never "
      "claims or consumes a qualification packet."
    )
  )
  parser.add_argument("--repeat", action="append", default=[], metavar="LABEL",
                      help="Run one measured repeat; repeatable")
  parser.add_argument("--output", type=Path, required=True)
  parser.add_argument("--seed-sha256", default=None)
  parser.add_argument("--mongo-uri", default="mongodb://127.0.0.1:27017/?directConnection=true")
  parser.add_argument("--qdrant-url", default="http://127.0.0.1:6333")
  parser.add_argument("--device", default="cpu")
  args = parser.parse_args()
  if not args.repeat:
    parser.error("at least one --repeat LABEL is required")
  if args.output.exists():
    parser.error("benchmark output already exists; refusing to overwrite evidence")
  if len(set(args.repeat)) != len(args.repeat):
    parser.error("repeat labels must be unique")

  # Development seed only: this benchmark never reads a qualification packet
  # and never touches the consumption registry.
  seed = bytes([7]) * 32
  dataset = generate_task050_development_dataset(seed)
  embedding = SentenceTransformerEmbeddingProvider(
    FROZEN_MODEL_NAME, revision=FROZEN_MODEL_REVISION, version="bge-m3-v1",
    device=args.device,
  )
  from pymongo import MongoClient
  from qdrant_client import QdrantClient
  suffix = uuid4().hex
  mongo = MongoClient(args.mongo_uri, serverSelectionTimeoutMS=3_000)
  qdrant = QdrantClient(url=args.qdrant_url, timeout=20)
  database_name = f"eisenhower_task109_benchmark_{suffix}"
  collection_name = f"task109_benchmark_{suffix}"
  alias = f"task109_benchmark_active_{suffix}"
  manager = QdrantCollectionManager(
    qdrant, alias=alias, vector_size=len(embedding.embed(["dimension probe"])[0]),
  )
  store = MongoCanonicalDocumentStore(mongo[database_name].rag_documents)
  projection = LlamaIndexQdrantProjection(qdrant, embedding, collection_name=alias)
  chunking_engine = LlamaIndexChunkingEngine(
    chunk_size=256, chunk_overlap=32, pipeline_version="llama-sentence-256-32-v1",
  )
  git_sha = subprocess.check_output(
    ["git", "rev-parse", "HEAD"], cwd=PROJECT_ROOT, text=True).strip()
  try:
    if mongo.admin.command("ping")["ok"] != 1.0:
      raise RuntimeError("isolated MongoDB is unavailable")
    manager.ensure_active(collection_name)
    _ingest_once(embedding, store, projection, chunking_engine, dataset.documents)
    dense = CanonicalRetriever(
      projection, store, embedding_version=embedding.version, chunking_engine=chunking_engine)
    lexical = CanonicalBm25Retriever(
      store, embedding_version=embedding.version, chunking_engine=chunking_engine,
      title_weight=2.0, text_weight=1.0)
    candidates, configurations = build_task050_candidates(dense, lexical)
    candidate, = candidates.values()
    repeats = {}
    for label in args.repeat:
      repeat = run_benchmark(
        retriever=candidate, cases=dataset.cases,
        model={"id": FROZEN_MODEL_NAME, "revision": FROZEN_MODEL_REVISION},
        git_sha=git_sha, seed_sha256=seed_commitment(seed),
      )
      repeats[label] = repeat
    report = {
      "schema_version": SCHEMA_VERSION,
      "layer": "retrieval_only",
      "candidate_configurations": configurations,
      "seed_sha256": seed_commitment(seed),
      "git_sha": git_sha,
      "host_before": collect_host_state(),
      "repeats": repeats,
      "summary": summarize_repeats(
        {label: repeat["case_latencies_ms"] for label, repeat in repeats.items()}),
    }
    report["host_after"] = collect_host_state()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
  finally:
    mongo.drop_database(database_name)
    try:
      qdrant.delete_collection(collection_name)
    except Exception:  # noqa: BLE001 - cleanup must not mask the benchmark result
      pass
  print(json.dumps({"output": str(args.output),
                    "worst_repeat_p95": report["summary"]["worst_repeat_p95"]},
                   ensure_ascii=False))
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
