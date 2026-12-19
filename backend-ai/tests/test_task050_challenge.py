"""Development contrast must preserve the baseline evidence and all labels."""
from app.rag.task049_evaluation import generate_task050_development_dataset
from scripts.run_task050_development import challenge_dataset


def test_challenge_changes_only_the_unstructured_wording():
  seed = bytes(range(32))
  base = generate_task050_development_dataset(seed)
  hard = challenge_dataset(seed)
  assert hard.documents == base.documents
  assert len(hard.cases) == 104
  changed = []
  for case, original in zip(hard.cases, base.cases, strict=True):
    assert case.model_copy(update={"task": original.task}) == original
    if case.task != original.task:
      changed.append(case)
      assert {"category:paraphrase", "category:no-answer-unstructured"}.intersection(case.tags)
  assert len({c.task for c in changed}) == 24
  for language in ("pl", "en"):
    assert sum(c.language == language and bool(c.relevant_document_ids) for c in changed) == 8


def test_each_required_document_is_removed_individually():
  from scripts.run_task050_development import missing_evidence_requests
  requests = list(missing_evidence_requests(bytes(range(32))))
  assert len(requests) == 80
  assert sum(len(request.context) == 1 for request in requests) == 32
  assert sum(request.language == "en" for request in requests) == 40


def test_local_gufo_rejects_missing_evidence():
  import os
  from types import SimpleNamespace
  import pytest
  from scripts import run_task050_llm_qualification as cli
  from scripts.run_task050_development import missing_evidence_requests

  if os.environ.get("TASK050_LIVE_CONTRAST") != "1":
    pytest.skip("Explicit local Gufo development run only")
  cli.verify_runtime(cli.GUFO)
  provider = cli.build_generator(SimpleNamespace(profile=cli.GUFO, base_url=cli.URL))
  try:
    for request in missing_evidence_requests(bytes(range(32))):
      result = provider.answer(request)
      assert result.output.status == "insufficient_evidence"
      assert not result.output.claims and not result.output.citations
  finally:
    provider.client.close()
