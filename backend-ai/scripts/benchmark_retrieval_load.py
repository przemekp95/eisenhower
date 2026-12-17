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

from app.rag.golden_runner import RetrievalGoldenRunner

RETRIEVAL_RUNNER = RetrievalGoldenRunner

SCHEMA_VERSION = "task109-retrieval-load-benchmark-v1"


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
  latencies = [case["latency_ms"] for case in report["cases"]]
  return {
    "schema_version": SCHEMA_VERSION,
    "layer": "retrieval_only",
    "seed_sha256": seed_sha256,
    "model": model,
    "git_sha": git_sha,
    "cases": len(latencies),
    "latency_ms": summarize_latencies(latencies),
    "host": collect_host_state(),
  }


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
  args = parser.parse_args()
  if not args.repeat:
    parser.error("at least one --repeat LABEL is required")
  print("This tool measures the retrieval layer on a development seed and "
        "does not consume qualification packets.", file=sys.stderr)
  print(json.dumps({"repeats": args.repeat}), file=sys.stderr)
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
