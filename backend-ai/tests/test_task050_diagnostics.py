"""Both orderings retain independent, redacted selection diagnostics."""
from hashlib import sha256
import json
from types import SimpleNamespace

import httpx
import pytest

from app.rag.llm_verification import _audit_orders
from app.rag.models import KnowledgeAnswerRequest, RetrievalHit
from scripts import run_task050_llm_qualification as cli


@pytest.mark.parametrize("sufficient", [True, False])
def test_audit_separates_veto_and_empty_selection(sufficient):
  text = "Private evidence."
  version = "task049-v1:" + sha256(text.encode()).hexdigest()
  hits = [RetrievalHit(
    chunk_id=key, document_id=key, text=text if key == "first" else "Other data.",
    score=1, title="Title",
    source_uri="file:///doc", tenant_id="t", embedding_version="v1",
    content_version=version) for key in ("first", "second")]
  case = SimpleNamespace(tenant_id="t", query_project_id=None, forbidden_document_ids=[],
                         stale_document_ids=[], task="Who is responsible?", language="en")
  replies = iter([{"sources": ["first"]}, {"sufficient": sufficient}, {"sources": []}])

  def respond(_):
    return httpx.Response(200, json={
      "model": cli.GUFO.model, "usage": {"completion_tokens_details": {"reasoning_tokens": 10}},
      "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(next(replies))}}]})

  provider = cli.build_generator(SimpleNamespace(base_url=cli.URL, profile=cli.GUFO))
  provider.client.close()
  with cli.gufo_client(transport=httpx.MockTransport(respond)) as client:
    provider.client = client
    result = provider.answer(KnowledgeAnswerRequest(task=case.task, context=hits, language="en"))
    row = _audit_orders(case, hits, result, provider)
  assert row["diagnostics"] == {"stage": "accepted" if sufficient else "veto",
                                "selected": [{"chunk_id": "first", "version": version}]}
  assert row["reverse"]["diagnostics"] == {"stage": "selector_refusal", "selected": []}
  assert row["citations"] == (["first"] if sufficient else [])
  assert text not in json.dumps(row) and case.task not in json.dumps(row)
  assert "selected_chunks" not in result.model_dump()
