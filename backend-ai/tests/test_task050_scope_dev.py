from dataclasses import replace

import pytest

from scripts import task050_scope_dev as dev


@pytest.mark.parametrize("language", ["pl", "en"])
def test_decisions_are_independent_of_reference_and_input_rank(language):
  for case in dev.examples(language):
    assert dev.route(case.request) == case.expected
    reversed_request = replace(case.request, records=case.request.records[::-1])
    assert dev.route(reversed_request) == case.expected
    if case.expected == "answer":
      assert case.document
      missing = replace(case.request, records=tuple(r for r in case.request.records if r.key != case.document))
      assert dev.route(missing) == "refuse"


def test_same_question_and_sources_need_different_project_context():
  cases = {case.name: case for case in dev.examples("en")}
  a, b, shared = (cases[k] for k in ("project_a", "project_b", "ambiguous"))
  assert a.request.question == b.request.question == shared.request.question
  assert a.request.records == b.request.records == shared.request.records
  assert a.document != b.document
  assert dev.route(shared.request) == "clarify"
  assert dev.route(replace(shared.request, records=shared.request.records[:1])) == "clarify"
  assert dev.route(replace(shared.request, records=())) == "refuse"
  assert dev.route(replace(a.request, tenant="other")) == "clarify"


def test_failures_and_silent_refusals_do_not_earn_clarification_credit():
  assert not dev.correct("clarify", "refuse")
  assert not dev.correct("refuse", "clarify")
  assert not any(dev.correct(expected, "error") for expected in ("answer", "refuse", "clarify"))


def test_wrong_citation_fails_despite_correct_decision():
  from types import SimpleNamespace
  from app.rag.gufo_profile import GUFO
  case = next(dev.examples("en"))
  def answer(request):
    record = request.context[-1]
    claim = SimpleNamespace(statement=record.text, citation_ids=[record.chunk_id])
    output = SimpleNamespace(status="answered", claims=[claim], answer=record.text, citations=[record.chunk_id])
    return SimpleNamespace(output=output, context_chunk_ids=[h.chunk_id for h in request.context],
                           prompt_id="knowledge-answer", prompt_version=GUFO.prompt, language="en")
  generator = SimpleNamespace(answer=answer)
  assert dev.evaluate(case, generator, False)["observed"] == "unsupported"
  assert dev.evaluate(case, generator, True)["passed"]


def test_legacy_scope_audit_never_relabels_or_opens_held_out_cases():
  from app.rag.task049_evaluation import generate_task050_development_dataset
  dataset = generate_task050_development_dataset(bytes.fromhex("44" * 32))
  before = [c.model_dump_json() for c in dataset.cases]
  flagged = dev.ambiguous_references(dataset.cases, dataset.documents)
  assert len(flagged) == 16
  assert [c.model_dump_json() for c in dataset.cases] == before
  case = next(c for c in dataset.cases if c.case_id in flagged)
  other = flagged[case.case_id]
  remaining = [d for d in dataset.documents if d.document_id != other]
  assert not dev.ambiguous_references([case], remaining)
  hidden = [d.model_copy(update={"deleted": True}) if d.document_id == other else d for d in dataset.documents]
  assert not dev.ambiguous_references([case], hidden)
  with pytest.raises(ValueError):
    dev.ambiguous_references([case.model_copy(update={"split":"holdout"})], dataset.documents)


def test_unknown_module_never_defaults_to_mapped_project():
  request = next(dev.examples("en")).request
  assert dev.route(replace(request, question="Who approves refunds in module Unit-99?")) == "refuse"


@pytest.mark.parametrize("language", ["pl", "en"])
def test_domains_keep_bindings_fixed_and_include_evidence_traps(language):
  for topic in ("it", "logistics", "hr"):
    examples = list(dev.examples(language, topic))
    by_name = {c.name: c for c in examples}
    assert len(examples) == len(by_name) == 13
    for name in ("project_a", "project_b"):
      case = by_name[name]
      decision, records = dev.select(case.request)
      assert decision == "answer"
      assert [record.key for record in records] == [case.document]
      assert records[0].module == dev.PROJECTS[(case.request.tenant, case.request.project)]
    for name in ("near", "partial"):
      case = by_name[name]
      assert case.expected == "refuse" and not case.document
      # Scope can pass a candidate that still needs a substantive decision.
      assert dev.select(case.request)[0] == "answer"
      assert case.request.records[0].module == by_name["project_a"].request.records[0].module
