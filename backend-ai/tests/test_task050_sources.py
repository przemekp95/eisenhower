"""TASK-050 extractive answer contract and independent citation checks."""
from hashlib import sha256
from types import SimpleNamespace
import json

import httpx
import pytest

from app.rag.errors import InvalidGenerationOutput
from app.rag.models import KnowledgeAnswerRequest, RetrievalHit
from scripts import run_task050_llm_qualification as cli


def source(key):
  text = f"Document PL-1234-{key} specifies {key}."
  return RetrievalHit(chunk_id=key, document_id="doc-"+key, title=key, text=text,
                      tenant_id="t", project_id="p", score=1., source_uri="file:///dev",
                      embedding_version="v", content_version="task049-v1:"+sha256(text.encode()).hexdigest())


def invoke(hits, selected, finish="stop", task="Find PL-1234-X and PL-1234-Y", review=None):
  calls = []
  def respond(request):
    calls.append(request)
    schema = json.loads(request.content)["response_format"]["json_schema"]
    if schema["name"] != "sufficiency":
      verdict = {"sources": selected}
    elif review is not None:
      verdict = review
    elif schema["schema"]["title"] == "ProcedureReview":
      verdict = {"same_operation": True, "same_scope": True, "covers_request": True}
    else:
      verdict = {"sufficient": True}
    return httpx.Response(200, json={"model": cli.GUFO.model,
      "usage": {"completion_tokens_details": {"reasoning_tokens": 1}},
      "choices": [{"finish_reason": finish,
                   "message": {"content": json.dumps(verdict)}}]})
  generator = cli.build_generator(SimpleNamespace(profile=cli.GUFO, base_url=cli.URL))
  generator.client.close()
  with cli.gufo_client(transport=httpx.MockTransport(respond)) as client:
    generator.client = client
    result = generator.answer(KnowledgeAnswerRequest(
      task=task, language="en", context=hits))
  return result, calls


def test_split_evidence_survives_reordering():
  x, y = source("X"), source("Y")
  for hits in ([x, y], [y, x]):
    result, calls = invoke(hits, ["X", "Y"])
    assert len(calls) == 2
    assert result.output.answer == x.text + "\n" + y.text
    assert [(c.statement, c.citation_ids) for c in result.output.claims] == [
      (x.text, ["X"]), (y.text, ["Y"])]


def test_missing_document_refuses_before_inference():
  result, calls = invoke([source("X")], [])
  assert not calls and result.output.status == "insufficient_evidence"


@pytest.mark.parametrize("selected,finish", [(["X"], "stop"), (["X","Z"], "stop"),
                                             (["X","X","Y"], "stop"), ([], "length")])
def test_bad_selection_is_not_a_valid_refusal(selected, finish):
  with pytest.raises(InvalidGenerationOutput):
    invoke([source("X"), source("Y")], selected, finish)


def test_multi_record_response_reviews_joint_evidence_and_exposes_each_claim():
  from app.rag.application import RagAnalysisService
  from app.rag.models import AccessScope
  hits = [source("X"), source("Y")]
  result, _ = invoke(hits, ["X", "Y"])
  combined = result.output.answer
  reviewer = SimpleNamespace(
    review=lambda *_: json.dumps({"evidence": [
      {"source": i, "quote": h.text} for i, h in enumerate(hits, 1)]}),
    is_procedure_record=lambda _: False,
    sufficiency_check=lambda q, quote, passage: quote == combined,
    supports=lambda q, answer, excerpt, others: answer == excerpt == combined)
  service = RagAnalysisService(SimpleNamespace(retrieve=lambda _: hits),
                               SimpleNamespace(answer=lambda _: result, knowledge_prompt_version="3.0.0"), None,
                               knowledge_reviewer=reviewer)
  scope = AccessScope(tenant_id="t", user_id="u", project_ids=["p"])
  query = "Find PL-1234-X and PL-1234-Y"
  response = service.answer(query, scope)
  assert response.status == "answered"
  assert [c.excerpt for c in response.citations] == [h.text for h in hits]
  reviewer.supports = lambda *_: False
  assert service.answer(query, scope).status == "insufficient_evidence"


def test_paired_audit_checks_source_versions_and_allows_only_rendered_claims():
  from app.rag.answer_audit import answer_checks
  from app.rag.llm_verification import pair_retrieval_and_answer
  from app.rag.golden import GoldenCase
  hits = [source("X"), source("Y")]
  case = GoldenCase(dataset_version="test", case_id="en", language="en",
                    task="Find PL-1234-X and PL-1234-Y", tenant_id="t", user_id="u",
                    project_ids=["p"], query_project_id="p", split="dev", answerability="answerable", tags=["multi"],
                    relevant_document_ids=[h.document_id for h in hits],
                    expected_content_versions={h.document_id:h.content_version for h in hits})
  report = pair_retrieval_and_answer([case], SimpleNamespace(retrieve=lambda _: hits),
                                      SimpleNamespace(answer=lambda req: invoke(req.context, ["X", "Y"])[0]), audit_answers=True)
  report["cases"] = [dict(case_id="en",language="en",relevant_document_ids=case.relevant_document_ids,
    expected_content_versions=case.expected_content_versions, retrieved_chunk_ids=["X","Y"],
    retrieved_document_ids=case.relevant_document_ids,
    retrieved_content_versions=[h.content_version for h in hits])]
  policy = {"answers": {"decision_accuracy_min": .98, "complete_min": .95}}
  assert answer_checks(report,policy)["answers.every_claim_supported"]
  assert report["answer_audit"]["en"]["reverse"]["visible"] == ["Y", "X"]
  assert answer_checks(report, policy)["answers.order_stable"]
  assert hits[0].text not in json.dumps(report)
  report["answer_audit"]["en"]["claims"][0]["version"] = hits[1].content_version
  assert not answer_checks(report,policy)["answers.every_claim_supported"]


def procedure(text="Procedure RT-204 describes returns.", title="Returns RT-204", key="A"):
  return source(key).model_copy(update={"title": title, "text": text,
    "content_version": "task049-v1:"+sha256(text.encode()).hexdigest()})


@pytest.mark.parametrize("query", ["Where is the procedure RT-204?", "Gdzie jest procedura rt-204?",
                                    "Find procedure RT-204", "Pokaż procedurę RT-204."])
def test_direct_navigation_requires_no_generation(query):
  doc = procedure()
  for hits in ([doc, source("B")], [source("B"), doc]):
    result, calls = invoke(hits, [], task=query)
    assert not calls and result.input_tokens == 0
    assert result.output.answer == doc.text
    assert result.output.citations == ["A"]


@pytest.mark.parametrize("hits", [
  [], [procedure("See procedure RT-204.")], [procedure(title="Draft RT-204")],
  [procedure("Procedure RT-204 describes returns. Withdrawn.")],
  [procedure("Procedure RT-204 will describe returns.")],
  [procedure("Procedure RT-204 describes returns.", title="RT-204-X")],
  [procedure("Procedure RT-204-X describes returns.")],
  [procedure(), procedure(key="B")],
  [procedure(), procedure("RT-204 was withdrawn.", title="notice", key="B")],
])
def test_unresolved_navigation_never_falls_back_to_guessing(hits):
  result, calls = invoke(hits, [], task="Where is procedure RT-204?")
  assert not calls and result.output.status == "insufficient_evidence"


@pytest.mark.parametrize("query", ["Where is procedure RT-204 stored?", "Who approved procedure RT-204?",
                                    "Gdzie jest procedura RT-204 i kto ją zatwierdził?"])
def test_questions_about_a_procedure_still_need_generation(query):
  result, calls = invoke([procedure()], [], task=query)
  assert len(calls) == 1 and result.output.status == "insufficient_evidence"


@pytest.mark.parametrize("task", ["RT-204", "Find RT-204.", "Pokaż RT-204", "Find record RT-204",
                                  "Znajdź rekord RT-204"])
def test_standalone_record_id(task):
  doc = procedure("Record RT-204: returns policy.")
  result, calls = invoke([doc], [], task=task)
  assert not calls and result.output.citations == ["A"]
  wrong, calls = invoke([doc], [], task="Where is procedure RT-204?")
  assert not calls and not wrong.output.citations


def test_service_navigation_without_model_or_semantic_reviewer():
  from app.rag.application import RagAnalysisService
  from app.rag.models import AccessScope
  doc = procedure()
  def unexpected(*_):
    pytest.fail("unexpected semantic review or inference")
  reviewer = SimpleNamespace(review=unexpected, supports=unexpected,
                             is_procedure_record=unexpected, sufficiency_check=unexpected)
  generator = cli.build_generator(SimpleNamespace(profile=cli.GUFO, base_url=cli.URL))
  generator.client.close()
  with cli.gufo_client(transport=httpx.MockTransport(unexpected)) as client:
    generator.client = client
    service = RagAnalysisService(SimpleNamespace(retrieve=lambda _: [doc]), generator, None,
                                 knowledge_reviewer=reviewer)
    result = service.answer("Where is procedure RT-204?", AccessScope(
      tenant_id="t", user_id="u", project_ids=["p"]))
    assert result.answer == doc.text and result.citations[0].document_id == doc.document_id


@pytest.mark.parametrize("order", [["X", "Y"], ["Y", "X"]])
def test_gufo_binds_claims_in_requested_order_even_if_selector_reverses(order):
  result, calls = invoke([source("X"), source("Y")], order, task="Find PL-1234-Y and PL-1234-X")
  assert result.output.citations == ["Y", "X"]
  assert [claim.statement for claim in result.output.claims] == [source("Y").text, source("X").text]
  assert len(calls) == 2


@pytest.mark.parametrize(("task", "record"), [
  ("How do I resume a printer queue?", "Queue resumption requires approval."),
  ("How do I change the region on my account?", "Regional failover requires approval."),
  ("How do I verify an email signature?", "Signature verification requires authorization."),
])
def test_generic_citation_cannot_borrow_domain_from_title_or_other_hit(task, record):
  generic = source("one").model_copy(update={"title": task, "text": record})
  other = source("two").model_copy(update={"text": task})
  result, calls = invoke([generic, other], ["one"], task=task)
  assert len(calls) == 1
  assert result.decision_stage == "scope_veto"
  assert result.output.status == "insufficient_evidence"
  assert not result.output.claims and not result.output.citations


@pytest.mark.parametrize("flag", [None, "same_operation", "same_scope", "covers_request"])
def test_scoped_review_keeps_original_request_and_requires_all_parts(flag):
  task = "Which rules apply when restarting a paused job queue?"
  text = "Queue resumption requires approval."
  hit = source("one").model_copy(update={"text": text})
  review = {key: key != flag for key in ("same_operation", "same_scope", "covers_request")}
  result, calls = invoke([hit], ["one"], task=task, review=review)
  assert len(calls) == 2
  body = json.loads(calls[-1].content)
  assert json.loads(body["messages"][-1]["content"]) == {"question": task, "records": [text]}
  assert set(body["response_format"]["json_schema"]["schema"]["required"]) == set(review)
  assert result.output.citations == ([] if flag else ["one"])
  assert result.output.answer == (None if flag else text)
  assert result.decision_stage == ("veto" if flag else "accepted")


@pytest.mark.parametrize("size", [281, 1000])
def test_extractive_claim_can_be_longer_than_its_preview(size):
  text = "a" * (size - 1) + "b"
  result, _ = invoke([source("one").model_copy(update={"text": text})], ["one"], task="What is recorded?")
  assert result.output.answer == text
  assert result.output.citations == ["one"]
  from app.rag.answer_evidence import exact_claims
  assert not exact_claims(result.output, {"one": text}, limit=280)
  assert not exact_claims(result.output, {"one": text[:-1] + "c"})


@pytest.mark.parametrize("content", [b"{", b"[]", b'{"usage": {}}'])
def test_bad_initial_gufo_response_is_a_controlled_failure(content):
  from app.rag.gufo_profile import SOURCE_TOKENS
  calls = []
  def respond(request):
    calls.append(request)
    return httpx.Response(200, content=content)
  with cli.gufo_client(transport=httpx.MockTransport(respond)) as client:
    with pytest.raises(InvalidGenerationOutput) as caught:
      client.post(cli.URL + "/chat/completions", json={
        "max_tokens": SOURCE_TOKENS,
        "response_format": {"json_schema": {"schema": {"title": "SourceSelection"}}}})
  assert len(calls) == 1
  assert caught.value.detail["stage"] == "selector"
  assert caught.value.detail["attempts"] == 1
