from collections import UserDict

from fastapi.testclient import TestClient

from app.response_runtime import (
  _chat_input_ids,
  _messages_with_schema,
  _schema_retry_messages,
  _strict_json_content,
  create_response_app,
)


class FakeGenerator:
  def complete(self, *, messages, response_schema, max_tokens, temperature, top_p, seed):
    assert messages == [{"role": "user", "content": "Answer from context"}]
    assert response_schema == {"type": "object"}
    assert (max_tokens, temperature, top_p, seed) == (64, 0.0, 1.0, 7)
    return '{"status":"insufficient_evidence"}', 12, 8


class FakeReranker:
  def score(self, text_1, text_2, *, max_tokens):
    assert text_1 == "query"
    assert text_2 == ["first", "second"]
    assert max_tokens == 192
    return [0.25, 0.75]


def _headers():
  return {"Authorization": "Bearer private-runtime-key"}


def test_schema_constraint_is_the_first_system_instruction_or_merged_into_it():
  schema = {"type": "object", "required": ["status"]}

  without_system = _messages_with_schema(
    [{"role": "user", "content": "Use the evidence"}], schema,
  )
  with_system = _messages_with_schema([
    {"role": "system", "content": "Never invent sources."},
    {"role": "user", "content": "Use the evidence"},
  ], schema)

  assert without_system[0]["role"] == "system"
  assert without_system[1]["role"] == "user"
  assert with_system[0]["content"].startswith("Never invent sources.\n")
  assert "Return only one JSON object" in with_system[0]["content"]
  assert [message["role"] for message in with_system] == ["system", "user"]


def test_chat_template_extracts_input_ids_from_transformers_batch_encoding():
  expected = object()

  class FakeTokenizer:
    def apply_chat_template(self, messages, **options):
      assert messages == [{"role": "user", "content": "bounded"}]
      assert options == {
        "tokenize": True, "add_generation_prompt": True, "return_tensors": "pt",
      }
      return UserDict({"input_ids": expected, "attention_mask": object()})

  assert _chat_input_ids(
    FakeTokenizer(), [{"role": "user", "content": "bounded"}],
  ) is expected


def test_strict_json_content_removes_unrequested_fields_without_inventing_required_data():
  schema = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
      "status": {"enum": ["answered", "insufficient_evidence"]},
    },
    "required": ["status"],
  }

  assert _strict_json_content(
    '{"status":"answered","citation_id":"outside-this-schema"}', schema,
  ) == '{"status":"answered"}'


def test_schema_retry_keeps_correction_in_the_leading_system_message():
  corrected = _schema_retry_messages([
    {"role": "system", "content": "Original constraints"},
    {"role": "user", "content": "Question"},
  ])

  assert [message["role"] for message in corrected] == ["system", "user"]
  assert corrected[0]["content"].startswith("Original constraints\n")
  assert "previous output was invalid" in corrected[0]["content"]
  assert "every required property" in corrected[0]["content"]


def test_response_runtime_requires_bearer_and_exposes_the_exact_model_identity():
  app = create_response_app(
    engine=FakeGenerator(), api_key="private-runtime-key",
    model_id="Qwen/Qwen3-4B-Instruct-2507", max_model_len=8192, runner="generation",
  )
  client = TestClient(app)

  assert client.get("/v1/models").status_code == 401
  response = client.get("/v1/models", headers=_headers())

  assert response.status_code == 200
  assert response.json() == {"data": [{
    "id": "Qwen/Qwen3-4B-Instruct-2507", "max_model_len": 8192,
  }]}


def test_generation_runtime_preserves_the_openai_json_schema_contract_and_limits():
  app = create_response_app(
    engine=FakeGenerator(), api_key="private-runtime-key",
    model_id="Qwen/Qwen3-4B-Instruct-2507", max_model_len=8192, runner="generation",
  )
  response = TestClient(app).post("/v1/chat/completions", headers=_headers(), json={
    "model": "Qwen/Qwen3-4B-Instruct-2507",
    "messages": [{"role": "user", "content": "Answer from context"}],
    "temperature": 0.0,
    "top_p": 1.0,
    "max_tokens": 64,
    "seed": 7,
    "response_format": {
      "type": "json_schema",
      "json_schema": {"name": "answer", "strict": True, "schema": {"type": "object"}},
    },
  })

  assert response.status_code == 200
  assert response.json()["choices"][0]["message"]["content"] == (
    '{"status":"insufficient_evidence"}'
  )
  assert response.json()["usage"] == {
    "prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20,
  }


def test_reranker_runtime_keeps_the_bounded_vllm_score_contract():
  model_id = (
    "BAAI/bge-reranker-v2-m3@953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e"
  )
  app = create_response_app(
    engine=FakeReranker(), api_key="private-runtime-key",
    model_id=model_id, max_model_len=192, runner="reranker",
  )
  client = TestClient(app)

  response = client.post("/v1/score", headers=_headers(), json={
    "model": model_id,
    "text_1": "query",
    "text_2": ["first", "second"],
    "truncate_prompt_tokens": 192,
  })

  assert response.status_code == 200
  assert response.json() == {"data": [
    {"index": 0, "score": 0.25}, {"index": 1, "score": 0.75},
  ]}
  too_many = client.post("/v1/score", headers=_headers(), json={
    "model": model_id, "text_1": "query", "text_2": ["x"] * 21,
    "truncate_prompt_tokens": 192,
  })
  assert too_many.status_code == 422


def _run_knowledge_generator(outputs, prompts, max_model_len=128):
  from contextlib import nullcontext
  from types import SimpleNamespace
  from app.generation.models import KnowledgeGroundedAnswer
  from app.response_runtime import TransformersGenerator

  class Input:
    def __init__(self, length):
      self.shape = (1, length)

    def to(self, target):
      assert target == "cuda"
      return self

  class Generated:
    def __getitem__(self, key):
      assert key[0] == 0 and key[1].start == prompts[-1][2]
      return Input(4)

  class Tokenizer:
    eos_token_id = 1

    def apply_chat_template(self, messages, **options):
      length = 20 if messages[-1]["role"] == "assistant" else 10
      prompts.append((messages, options, length))
      return Input(length)

    def decode(self, _tokens, **_kwargs):
      return next(outputs)

  generator = TransformersGenerator.__new__(TransformersGenerator)
  generator.torch = SimpleNamespace(inference_mode=nullcontext)
  generator.model = SimpleNamespace(generate=lambda inputs, **kwargs: Generated())
  generator.tokenizer = Tokenizer()
  generator.max_model_len = max_model_len
  schema = KnowledgeGroundedAnswer.model_json_schema()
  schema["properties"]["citation_id"]["enum"] = ["source"]
  return generator.complete(
    messages=[{"role": "user", "content": "Question"}], response_schema=schema,
    max_tokens=16, temperature=0, top_p=1, seed=None,
  )


_MISSING_STATUS = '{"answer":"ignored draft","citation_id":"source","no_answer_reason":"none"}'


def test_retry_supplies_only_missing_key_and_revalidates_new_answer():
  import json
  prompts = []
  suffix = '"answered","answer":"New answer","citation_id":"source","no_answer_reason":"none"}'
  result, prompt_tokens, completion_tokens = _run_knowledge_generator(
    iter([_MISSING_STATUS, suffix, "{}"]), prompts,
  )
  assert json.loads(result) == {
    "status": "answered", "answer": "New answer", "citation_id": "source", "no_answer_reason": "none",
  }
  assert len(prompts) == 2 and prompts[0][0][-1]["role"] == "user"
  assert prompts[1][0][-1] == {"role": "assistant", "content": '{"status":'}
  assert prompts[1][1]["continue_final_message"] is True
  assert not prompts[1][1].get("add_generation_prompt")
  assert "ignored draft" not in repr(prompts[1])
  assert (prompt_tokens, completion_tokens) == (30, 8)


def test_retry_respects_total_context_and_never_chooses_status_or_citation():
  import pytest
  with pytest.raises(ValueError, match="context bound"):
    _run_knowledge_generator(iter([_MISSING_STATUS, "{}", "{}"]), [], max_model_len=35)
  for suffix in (
    '"insufficient_evidence","answer":"No","citation_id":"source","no_answer_reason":"none"}',
    '"answered","answer":"No","citation_id":"other","no_answer_reason":"none"}',
    '"answered","answer":"No","citation_id":"source"}',
  ):
    prompts = []
    with pytest.raises(ValueError):
      _run_knowledge_generator(iter([_MISSING_STATUS, suffix, "{}"]), prompts)
    assert len(prompts) == 3
    assert prompts[2][0][-1]["role"] == "user"


def test_unrelated_json_failures_do_not_prefill_a_knowledge_decision():
  import pytest
  prompts = []
  with pytest.raises(ValueError):
    _run_knowledge_generator(iter(['{"status":"answered"}', "bad json", "{}"]), prompts)
  assert len(prompts) == 3
  assert all(messages[-1]["role"] == "user" for messages, _, _ in prompts)
