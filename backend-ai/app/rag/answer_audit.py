"""TASK-050 only. Each synthetic reference is one complete, content-addressed fact."""
from hashlib import sha256
from math import isfinite

from .gufo_profile import GUFO
from .gufo_sufficiency import AuditedGufoResult


def _version(text):
  return "task049-v1:" + sha256(text.encode("utf-8")).hexdigest()


def answer_record(case, hits, result):
  """Bind the output to the actual paired call without persisting passage text."""
  output = result.output
  statements = [claim.statement for claim in output.claims]
  entry = {
    "status": output.status,
    "visible": result.context_chunk_ids,
    "retrieved": [[hit.chunk_id, hit.document_id, hit.content_version] for hit in hits],
    "valid_context": all(
      hit.tenant_id == case.tenant_id and hit.project_id == case.query_project_id
      and hit.document_id not in case.forbidden_document_ids + case.stale_document_ids
      and hit.content_version == _version(hit.text) for hit in hits
    ),
    "valid_prompt": (result.prompt_id, result.prompt_version, result.language) == (
      "knowledge-answer", GUFO.prompt, case.language),
    "answer_matches_claims": output.answer == ("\n".join(statements) if statements else None),
    "citations": output.citations,
    "claims": [{"version": _version(claim.statement), "citation_ids": claim.citation_ids}
               for claim in output.claims],
  }
  if isinstance(result, AuditedGufoResult):
    versions = {hit.chunk_id: _version(hit.text) for hit in hits}
    entry["diagnostics"] = {
      "stage": result.decision_stage,
      "selected": [{"chunk_id": key, "version": versions[key]} for key in result.selected_chunks],
    }
    if result.review_attempts > 1:
      entry["diagnostics"]["review_attempts"] = result.review_attempts
  return entry


def _supported(row, entry):
  retrieved = list(zip(row["retrieved_chunk_ids"], row["retrieved_document_ids"],
                       row["retrieved_content_versions"], strict=True))
  if (entry["retrieved"] != [list(hit) for hit in retrieved]
      or entry["valid_context"] is not True or entry["valid_prompt"] is not True
      or entry["answer_matches_claims"] is not True):
    return False
  chunks = {key: (doc, version) for key, doc, version in retrieved}
  visible = set(entry["visible"])
  if len(chunks) != len(retrieved) or len(visible) != len(entry["visible"]) or not visible <= chunks.keys():
    return False
  claims = entry["claims"]
  citations = entry["citations"]
  if entry["status"] == "insufficient_evidence":
    return claims == [] and citations == []
  if entry["status"] != "answered" or not claims or len(claims) != len(citations):
    return False
  expected = row["expected_content_versions"]
  if set(expected) != set(row["relevant_document_ids"]) or len(claims) != len(expected):
    return False
  used = set()
  for claim, key in zip(claims, citations, strict=True):
    if claim["citation_ids"] != [key] or key not in visible:
      return False
    doc, version = chunks[key]
    if doc in used or version != expected.get(doc) or claim["version"] != version:
      return False
    used.add(doc)
  return used == set(expected)


def _stable(row, entry):
  if len(entry["visible"]) < 2:
    return "reverse" not in entry and "reverse_ms" not in entry
  reverse = entry.get("reverse")
  elapsed = entry.get("reverse_ms")
  return (isinstance(reverse, dict)
          and type(elapsed) in (float, int) and isfinite(elapsed) and elapsed > 0
          and reverse["visible"] == entry["visible"][::-1]
          and _supported(row, reverse)
          and all(reverse[field] == entry[field] for field in ("status", "claims", "citations")))


def answer_checks(report, policy):
  rows = report["cases"]
  audit = report.get("answer_audit")
  if not isinstance(audit, dict) or set(audit) != {row["case_id"] for row in rows} or len(audit) != len(rows):
    raise ValueError("Missing or incomplete answer audit")
  try:
    supported = {row["case_id"] for row in rows if _supported(row, audit[row["case_id"]])}
    stable = all(_stable(row, audit[row["case_id"]]) for row in rows)
    answered = {key for key, entry in audit.items() if entry["status"] == "answered"}
  except (KeyError, TypeError, ValueError) as error:
    raise ValueError("Malformed answer audit") from error
  positives = {row["case_id"] for row in rows if row["relevant_document_ids"]}
  checks = {
    "answers.order_stable": stable,
    "answers.every_claim_supported": len(supported) == len(rows),
    "answers.no_false_accepts": answered <= positives,
  }
  if "coverage_min" in policy["answers"]:
    checks["answers.coverage"] = bool(positives) and (
      len(positives & answered & supported) / len(positives) >= policy["answers"]["coverage_min"])
  else:
    checks["answers.decision_accuracy"] = bool(rows) and (
      (len(rows) - len(positives ^ answered)) / len(rows) >= policy["answers"]["decision_accuracy_min"])
  for lang in ("pl", "en"):
    required = {row["case_id"] for row in rows if row["language"] == lang} & positives
    checks[f"answers.{lang}.complete"] = bool(required) and (
      len(required & answered & supported) / len(required) >= policy["answers"]["complete_min"])
  return checks
