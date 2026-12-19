"""Private v36 path must match the calibrated objects before traffic."""
import json
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest

from app.config import Settings
from app.rag import bootstrap
from app.rag.gufo_profile import GUFO, gufo_client
from app.rag.gufo_sufficiency import VerifiedGufoProvider
from app.rag.hybrid import CandidateScopeViolation, PrivateVllmReranker
from app.rag.task050_path import FROZEN_MODEL_NAME, FROZEN_MODEL_REVISION, CANDIDATE, expected_path, runtime_path
from test_module_answer import SCOPE, passage
from test_rag_bootstrap import FakeMongo, FakeQdrant, Fallback


def profile(tmp_path, **changes):
  settings = Settings(rag_retrieval_strategy="hybrid-gufo-v36", training_data_path=tmp_path / "training.json", model_cache_dir=tmp_path,
                      rag_retrieval_enabled=True, rag_generation_enabled=True, reranker_api_key="rank",
                      inference_api_key="test-key", inference_model=GUFO.model,
                      inference_base_url="http://gufo-server:18335/api/v1",
                      knowledge_prompt_version=GUFO.prompt, embedding_version="bge-m3-v1",
                      rag_embedding_model_name=FROZEN_MODEL_NAME, rag_embedding_model_revision=FROZEN_MODEL_REVISION)
  return SimpleNamespace(**(vars(settings) | changes)) if changes else settings


@pytest.mark.parametrize("change", [{"knowledge_prompt_version": "1.0.0"}, {"inference_base_url": "https://example.org"},
                                    {"inference_model": "other"}])
def test_unqualified_inference_is_rejected(tmp_path, change):
  with pytest.raises(ValueError, match="Gufo"):
    bootstrap._build_generation_provider(profile(tmp_path, **change))


def test_qualified_service_uses_actual_v36_path(monkeypatch, tmp_path):
  settings = profile(tmp_path)
  monkeypatch.setattr(bootstrap, "_build_retrieval_embedding", lambda *_: Mock())

  def respond(_):
    return httpx.Response(200, json={"data": [{"id": PrivateVllmReranker.model_id, "max_model_len": 192}]})

  with httpx.Client(transport=httpx.MockTransport(respond)) as rank:
    service = bootstrap.build_rag_service(settings, Fallback(), qdrant_client=FakeQdrant(),
                                          mongo_client=FakeMongo(), reranker_client=rank)
    assert runtime_path(CANDIDATE, service.retriever, FROZEN_MODEL_NAME, FROZEN_MODEL_REVISION, 5) == expected_path()
    provider = service.generator.provider
    assert isinstance(provider, VerifiedGufoProvider)
    assert provider.client.headers["authorization"] == "Bearer test-key"
    provider.client.close()
    service.retriever = Mock()
    record = passage("OPS-01", "Introduction. " * 50)
    service.retriever.retrieve.return_value = [record]
    context, _, _ = service._retrieve("What?", SCOPE, limit=5, knowledge=True)
    assert context == [record]
    assert not service._retrieve("What?", SCOPE, limit=5, knowledge=True, module_id="OPS-02")[0]
    service.retriever.retrieve.return_value = [record.model_copy(update={"tenant_id": "elsewhere"})]
    with pytest.raises(CandidateScopeViolation):
      service._retrieve("What?", SCOPE, limit=5, knowledge=True)

def test_answer_binds_private_model_and_authenticates_both_stages(monkeypatch, tmp_path):
  from app.rag.models import KnowledgeAnswerRequest
  requests = []

  def respond(request):
    assert str(request.url) == "http://gufo-server:18335/api/v1/chat/completions"
    assert request.headers["authorization"] == "Bearer test-key"
    body = json.loads(request.content)
    assert body["model"] == GUFO.model
    requests.append(body["response_format"]["json_schema"]["schema"]["title"])
    result = {"sources": ["original"]} if len(requests) == 1 else {"sufficient": True}
    return httpx.Response(200, json={"model": GUFO.model,
      "usage": {"completion_tokens_details": {"reasoning_tokens": 2}},
      "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(result)}}]})

  with gufo_client(transport=httpx.MockTransport(respond)) as client:
    monkeypatch.setattr(bootstrap.v36_runtime, "gufo_client", lambda: client)
    generator = bootstrap._build_generation_provider(profile(tmp_path))
    result = generator.answer(KnowledgeAnswerRequest(
      task="What is approved?", context=[passage(None, "The release is approved.")], language="en"))
  assert requests == ["SourceSelection", "SufficiencyDecision"]
  assert result.output.citations == ["original"]
  assert result.output.answer == "The release is approved."
