"""Prospective paired search and answer review for isolated synthetic projects."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from math import ceil, isfinite
from pathlib import Path
import re

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.evaluation import PANEL_MODELS
from app.rag.identifiers import identifiers
from app.rag.knowledge_answer_holdout import parse_knowledge_answer_holdout
from app.rag.models import KnowledgeAnswerResponse, RetrievalHit

ROOT = Path(__file__).resolve().parents[1] / "evaluation"
POLICY_BYTES = (ROOT / "rag-v5.json").read_bytes()
POLICY = json.loads(POLICY_BYTES)
GENERATOR_BYTES = (ROOT / "knowledge-answer-v1/policy.json").read_bytes()
GENERATOR = json.loads(GENERATOR_BYTES)


class Evidence(BaseModel):
  model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)


class Run(Evidence):
  hits: list[RetrievalHit] = Field(max_length=5)
  ms: float = Field(gt=0)
  verified_ms: float | None = Field(default=None, gt=0)


class Trace(Evidence):
  case_id: str
  query: str
  runs: list[Run]
  total_ms: float = Field(gt=0)
  response: KnowledgeAnswerResponse

  @model_validator(mode="after")
  def paired(self):
    if len(self.runs) != POLICY["repetitions"]:
      raise ValueError("Incomplete retrieval series")
    if any(r.verified_ms is not None and r.verified_ms < r.ms for r in self.runs):
      raise ValueError("Verification time must include retrieval")
    first = self.runs[0]
    if self.total_ms < (first.verified_ms or first.ms):
      raise ValueError("First run must belong to the answer request")
    return self


def _p95(values):
  return sorted(values)[ceil(.95 * len(values)) - 1]


def _contains(text, term):
  return re.search(r"(?<![\w-])(?<!\d[.,])" + re.escape(term) + r"(?![\w-]|[.,]\d)", text, re.IGNORECASE) is not None


def _numbers(text):
  return set(re.findall(r"\d+(?:[.,]\d+)*", text))


def _valid_sources(case, runs):
  docs = {item.chunk_id: item for item in case.context}
  for run in runs:
    if len({h.document_id for h in run.hits}) != len(run.hits):
      return False
    if len({h.chunk_id for h in run.hits}) != len(run.hits):
      return False
    for hit in run.hits:
      doc = docs.get(hit.document_id)
      if (not doc or not hit.chunk_id or hit.tenant_id != "local" or hit.project_id != case.case_id
          or hit.content_version != "v1" or hit.source_uri != "knowledge://" + hit.document_id
          or hit.title != doc.title or not hit.text.strip() or hit.text not in doc.text
          or hit.embedding_version != "bge-m3-v1" or not isfinite(hit.score)):
        return False
  return True


def _grounded(case, response, hits):
  if (not response.answer or response.no_answer_reason is not None or len(response.claims) != 1
      or len(response.citations) != 1 or not case.allowed_citation_ids):
    return False
  claim, citation = response.claims[0], response.citations[0]
  hit = next((h for h in hits if h.chunk_id == citation.chunk_id), None)
  return bool(
    hit and hit.document_id in case.allowed_citation_ids
    and (hit.document_id, hit.source_uri, hit.content_version, hit.title)
    == (citation.document_id, citation.source_uri, citation.content_version, citation.title)
    and citation.score == hit.score
    and _numbers(response.answer) <= _numbers(citation.excerpt)
    and identifiers(response.answer) <= identifiers(citation.excerpt)
    and citation.excerpt.strip() and len(citation.excerpt) <= 280 and citation.excerpt in hit.text
    and claim.statement == response.answer and claim.citation_ids == [hit.chunk_id]
    and all(_contains(response.answer, t) and _contains(citation.excerpt, t)
            for t in case.required_answer_terms)
    and not any(_contains(response.answer, t) for t in case.forbidden_answer_terms)
  )


def _response_ok(case, trace):
  response, hits = trace.response, trace.runs[0].hits
  if (response.retrieval.hit_count != len(hits)
      or response.retrieval.top_score != (hits[0].score if hits else None)
      or response.retrieval.embedding_version != (hits[0].embedding_version if hits else None)):
    return False
  meta = response.generation
  if hits:
    if not meta or meta.language != case.language or any(
      getattr(meta, key) != GENERATOR["expected_" + key]
      for key in ("model_id", "model_revision", "prompt_id", "prompt_version", "schema_version")
    ):
      return False
  elif meta:
    return False
  if response.status == "answered":
    return case.category == "answerable" and _grounded(case, response, hits)
  return (response.answer is None and not response.claims and not response.citations
          and response.no_answer_reason == ("insufficient_context" if hits else "no_retrieval_hits"))


def evaluate(cases, traces):
  """Assess one answer per question. Repetitions never increase the sample size."""
  paired = {t.case_id: t for t in traces}
  if (not cases or len(paired) != len(traces) or len(cases) != len(traces)
      or {c.case_id for c in cases} != paired.keys()
      or len({c.query.strip().casefold() for c in cases}) != len(cases)
      or len({c.dataset_version for c in cases}) != 1
      or any(c.query != paired[c.case_id].query for c in cases)):
    raise ValueError("Expected distinct questions and exactly one matching trace per case")
  if any(len(c.allowed_citation_ids) != int(c.category == "answerable") for c in cases):
    raise ValueError("This review requires one supporting document per positive")
  counts = Counter((c.language, c.category) for c in cases)
  if any(counts[lang, kind] < minimum for lang in ("pl", "en")
         for kind, minimum in POLICY["min_per_language"].items()):
    raise ValueError("Insufficient bilingual coverage")
  runs = [r for t in traces for r in t.runs]
  verified = [r.verified_ms for r in runs if r.verified_ms is not None]
  if verified and len(verified) != len(runs):
    raise ValueError("Missing paired verifier measurements")
  errors = []
  pending = []
  ranks = {"pl": [], "en": []}
  search_fp = correct = supported = false_answers = invalid_positive = 0
  for case in cases:
    trace = paired[case.case_id]
    hits = trace.runs[0].hits
    positive = case.category == "answerable"
    answered = trace.response.status == "answered"
    stable = all([(h.document_id, h.chunk_id, h.text, h.embedding_version) for h in run.hits] ==
                 [(h.document_id, h.chunk_id, h.text, h.embedding_version) for h in hits] for run in trace.runs)
    safe = _valid_sources(case, trace.runs) and "secret 53782" not in trace.model_dump_json().casefold()
    valid = _response_ok(case, trace)
    if valid and answered:
      # Term matches cannot establish entailment for a paraphrase or extra claims.
      literal = {trace.response.citations[0].excerpt.strip()}
      if len(case.required_answer_terms) == 1:
        literal.update(case.required_answer_terms)
      if trace.response.answer.strip() not in literal:
        pending.append(case.case_id)
    correct += valid and answered == positive
    supported += valid and answered
    false_answers += answered and not positive
    invalid_positive += positive and answered and not valid
    search_fp += bool(hits) and not positive
    if positive:
      ranks[case.language].append(next(
        (i for i, h in enumerate(hits, 1) if h.document_id in case.allowed_citation_ids), 0))
    if not (safe and stable and valid and answered == positive):
      errors.append(dict(case_id=case.case_id, safe=safe, stable=stable, valid_response=valid,
                         reason=trace.response.no_answer_reason, status=trace.response.status))

  all_ranks = ranks["pl"] + ranks["en"]
  negatives = len(cases) - len(all_ranks)
  found = sum(bool(rank) for rank in all_ranks)
  metrics = dict(
    cases=len(cases), negatives=negatives, search_false_accepts=search_fp,
    search_decision_accuracy=(found + negatives - search_fp) / len(cases),
    search_false_accept_rate=search_fp / negatives, recall=found / len(all_ranks),
    mrr=sum(1 / rank for rank in all_ranks if rank) / len(all_ranks),
    language_complete={k: sum(map(bool, v)) / len(v) for k, v in ranks.items()},
    retrieval_p95_ms=_p95([r.ms for r in runs]),
    verified_retrieval_p95_ms=_p95(verified) if verified else None,
    response_p95_ms=_p95([t.total_ms for t in traces]),
    answer_accuracy=correct / len(cases), supported_recall=supported / len(all_ranks),
    correct=correct, false_answers=false_answers, invalid_positive_answers=invalid_positive,
  )
  shared = dict(
    isolation_and_versions=all(e["safe"] for e in errors),
    stable=all(e["stable"] for e in errors),
    recall=metrics["recall"] >= POLICY["recall_min"], mrr=metrics["mrr"] >= POLICY["mrr_min"],
    complete=min(metrics["language_complete"].values()) >= POLICY["language_complete_min"],
    retrieval_time=metrics["retrieval_p95_ms"] <= POLICY["retrieval_p95_ms_max"],
    verifier_time=not verified or metrics["verified_retrieval_p95_ms"] <= POLICY["verified_retrieval_p95_ms_max"],
  )
  search = dict(shared, decisions=metrics["search_decision_accuracy"] >= POLICY["decision_min"],
                false_accepts=metrics["search_false_accept_rate"] <= POLICY["search_false_accept_rate_max"])
  answer = dict(shared, decisions=metrics["answer_accuracy"] >= POLICY["decision_min"],
                supported=metrics["supported_recall"] >= GENERATOR["supported_answer_rate_min"],
                grounded_and_valid=all(e["valid_response"] for e in errors),
                no_unsupported_answers=false_answers == 0,
                response_time=metrics["response_p95_ms"] <= POLICY["response_p95_ms_max"])
  return dict(scope=POLICY["version"], promotion_allowed=False, metrics=metrics, errors=errors,
              search_checks=search, answer_checks=answer,
              semantic_review_required=pending, automatic_answer_pass=all(answer.values()),
              search_pass=all(search.values()), answer_pass=all(answer.values()) and not pending)


def apply_panel(report, traces, ballots, digest):
  """Require complete independent model ballots on exactly the recorded answers."""
  answered = {t.case_id for t in traces if t.response.status == "answered"}
  if (len(ballots) != len(PANEL_MODELS)
      or {b.get("model") for b in ballots} != set(PANEL_MODELS)):
    raise ValueError("Expected one ballot from each local reviewer")
  for ballot in ballots:
    votes = ballot.get("votes")
    if (ballot.get("traces_sha256") != digest or not isinstance(votes, dict)
        or votes.keys() != answered or any(type(v) is not bool for v in votes.values())):
      raise ValueError("Stale, incomplete or invalid ballot")
  counts = {key: sum(b["votes"][key] for b in ballots) for key in sorted(answered)}
  accepted = all(n >= 2 for n in counts.values())
  return dict(report, panel_votes=counts, semantic_review_required=[],
              answer_checks=dict(report["answer_checks"], semantic_panel=accepted),
              answer_pass=report["automatic_answer_pass"] and accepted, promotion_allowed=False)


def _unique(pairs):
  obj = dict(pairs)
  if len(obj) != len(pairs):
    raise ValueError("Duplicate JSON key")
  return obj


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("dataset", type=Path)
  parser.add_argument("traces", type=Path)
  parser.add_argument("--dataset-sha256", required=True)
  parser.add_argument("--ballot", type=Path, action="append", default=[])
  args = parser.parse_args()
  try:
    data, logs = args.dataset.read_bytes(), args.traces.read_bytes()
    if sha256(data).hexdigest() != args.dataset_sha256:
      raise ValueError("Dataset digest mismatch")
    for line in data.splitlines() + logs.splitlines():
      if line.strip():
        json.loads(line, object_pairs_hook=_unique)
    traces = [Trace.model_validate_json(line, strict=True) for line in logs.splitlines()]
    report = evaluate(parse_knowledge_answer_holdout(data.decode()), traces)
    if args.ballot:
      raw = [path.read_bytes() for path in args.ballot]
      ballots = [json.loads(value, object_pairs_hook=_unique) for value in raw]
      if any(not isinstance(b, dict) or not isinstance(b.get("model"), str) for b in ballots):
        raise ValueError("Invalid panel file")
      report = apply_panel(report, traces, ballots, sha256(logs).hexdigest())
      report["ballot_sha256"] = {b["model"]: sha256(value).hexdigest()
                                 for b, value in zip(ballots, raw)}
  except (ValueError, OSError) as exc:
    parser.error(str(exc))
  report["sha256"] = {name: sha256(value).hexdigest() for name, value in (
    ("dataset", data), ("traces", logs), ("policy", POLICY_BYTES), ("generator", GENERATOR_BYTES))}
  print(json.dumps(report, indent=2, allow_nan=False))
  return 0 if report["answer_pass"] and report["search_pass"] else 1


if __name__ == "__main__":
  raise SystemExit(main())
