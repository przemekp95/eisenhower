"""Standalone synthetic scope diagnostic, never a TASK-050 qualification packet."""
from dataclasses import dataclass, replace
from hashlib import sha256
import json
from types import SimpleNamespace

from scripts.task050_scope_topics import TOPICS
from app.rag.answer_audit import answer_record, _supported
from app.rag.canonical import canonical_document_is_visible
from app.rag.task049_evaluation import _CONCEPTS, _PARAPHRASE_CONCEPT
from app.rag.errors import GenerationProviderError
from app.rag.golden import GoldenCase
from app.rag.identifiers import identifiers
from app.rag.models import AccessScope, KnowledgeAnswerRequest, RetrievalHit, RetrievalQuery

def ambiguous_references(cases, documents):
  """Diagnose the bilingual synthetic generator only. Never feed labels into select()."""
  translations = {pl[0]: en[0] for pl, en in zip(_CONCEPTS["pl"], _CONCEPTS["en"], strict=True)}
  translations.update({v: k for k, v in translations.items()})
  topics = {}
  for doc in documents:
    match = _PARAPHRASE_CONCEPT.match(doc.text)
    if match:
      topics[doc.document_id] = (doc, match[1], doc.text.split()[1].rstrip(":"))
  flagged = {}
  for case in cases:
    if case.split != "dev" or case.dataset_version != "task050-development-v1":
      raise ValueError("Only synthetic development inputs are accepted")
    if "category:paraphrase" not in case.tags or len(case.relevant_document_ids) != 1:
      continue
    query = RetrievalQuery(text=case.task, project_id=case.query_project_id, scope=AccessScope(
      tenant_id=case.tenant_id, user_id=case.user_id, project_ids=case.project_ids, roles=case.roles))
    target, topic, code = topics[case.relevant_document_ids[0]]
    if not canonical_document_is_visible(target, query) or code.casefold() in case.task.casefold():
      continue
    for other, concept, module in topics.values():
      if (concept == translations[topic] and module != code and module.casefold() not in case.task.casefold()
          and canonical_document_is_visible(other, query)):
        flagged[case.case_id] = other.document_id
        break
  return flagged


# Simulated trusted directory, independent of the order or number of retrieved hits.
PROJECTS = {("demo", "east"): "unit-12", ("demo", "west"): "unit-38"}
MODULES = frozenset(PROJECTS.values())


@dataclass(frozen=True)
class Record:
  key: str
  module: str | None
  text: str


@dataclass(frozen=True)
class Request:
  language: str
  question: str
  records: tuple[Record, ...]
  project: str = "shared"
  tenant: str = "demo"


@dataclass(frozen=True)
class Example:
  name: str
  request: Request
  expected: str
  document: str | None = None


def examples(language, topic="refund"):
  if language == "pl":
    question = "Kto zatwierdza zwrot?"
    suffix = " w module "
    texts = ("Moduł Unit-12: zwrot zatwierdza kierownik.",
             "Moduł Unit-38: zwrot zatwierdza księgowy.",
             "Zwrot zatwierdza dyrektor.")
  elif language == "en":
    question = "Who approves the refund?"
    suffix = " in module "
    texts = ("Module Unit-12: the manager approves the refund.",
             "Module Unit-38: the accountant approves the refund.",
             "The director approves the refund.")
  else:
    raise ValueError("Unsupported language")
  if topic != "refund":
    facts = TOPICS[topic][language]
    label = "Moduł" if language == "pl" else "Module"
    question = facts.question
    texts = (f"{label} Unit-12: {facts.east}", f"{label} Unit-38: {facts.west}", facts.general)
    near = Record("near", "unit-12", f"{label} Unit-12: {facts.near}")
    yield Example("near", Request(language, question, (near,), "east"), "refuse")
    partial = Record("partial", "unit-12", texts[0])
    yield Example("partial", Request(language, facts.compound, (partial,), "east"), "refuse")
  a = Record("first", "unit-12", texts[0])
  b = Record("second", "unit-38", texts[1])
  general = Record("general", None, texts[2])
  explicit = question[:-1] + suffix + "Unit-12?"
  yield Example("project_a", Request(language, question, (a, b), "east"), "answer", a.key)
  yield Example("project_b", Request(language, question, (a, b), "west"), "answer", b.key)
  yield Example("explicit", Request(language, explicit, (a, b)), "answer", a.key)
  yield Example("general", Request(language, question, (general,)), "answer", general.key)
  yield Example("ambiguous", Request(language, question, (a, b)), "clarify")
  yield Example("only_one_hit", Request(language, question, (b,)), "clarify")
  yield Example("conflict", Request(language, explicit, (a, b), "west"), "clarify")
  yield Example("missing", Request(language, explicit, (b,)), "refuse")
  yield Example("mapped_missing", Request(language, question, (a,), "west"), "refuse")
  unknown = question[:-1] + suffix + "Unit-99?"
  yield Example("unknown", Request(language, unknown, (a, b), "east"), "refuse")
  yield Example("empty", Request(language, question, ()), "refuse")


def select(request):
  """Route only pre-authorized synthetic hits. No access to Example or its labels."""
  if not request.records:
    return "refuse", ()
  codes = identifiers(request.question)
  if codes - MODULES:
    return "refuse", ()
  mapped = PROJECTS.get((request.tenant, request.project))
  if len(codes) > 1 or (codes and mapped and mapped not in codes):
    return "clarify", ()
  module = next(iter(codes), mapped)
  if not module and any(r.module for r in request.records):
    return "clarify", ()
  records = tuple(r for r in request.records if r.module == module)
  return ("answer" if records else "refuse"), records


def route(request):
  return select(request)[0]


def correct(expected, observed):
  return expected == observed and observed in {"answer", "refuse", "clarify"}


def hit(record, request, position):
  digest = sha256(record.text.encode()).hexdigest()
  return RetrievalHit(document_id=record.key, chunk_id=digest, text=record.text,
                      title="Record", score=1/(position+1), source_uri="file:///synthetic",
                      tenant_id=request.tenant, project_id=request.project,
                      embedding_version="dev", content_version="task049-v1:"+digest)


def predict(request, generator, scoped):
  action, records = select(request) if scoped else ("answer", request.records)
  if action != "answer":
    return action, [], None
  hits = [hit(record, request, i) for i, record in enumerate(records)]
  try:
    result = generator.answer(KnowledgeAnswerRequest(
      task=request.question, language=request.language, context=hits))
  except GenerationProviderError:
    return "error", hits, None
  return ("answer" if result.output.status == "answered" else "refuse"), hits, result


def evaluate(example, generator, scoped):
  req = example.request
  observed, hits, result = predict(req, generator, scoped)
  citations = []
  if result is not None:
    versions = {r.key: hit(r, req, 0).content_version for r in req.records if r.key == example.document}
    case = GoldenCase(dataset_version="scope-dev", case_id=example.name, task=req.question,
                      language=req.language, tenant_id=req.tenant, user_id="dev",
                      project_ids=[req.project], query_project_id=req.project, split="dev", tags=["synthetic-scope"],
                      answerability="answerable" if versions else "no_answer")
    entry = answer_record(case, hits, result)
    row = dict(retrieved_chunk_ids=[h.chunk_id for h in hits],
               retrieved_document_ids=[h.document_id for h in hits],
               retrieved_content_versions=[h.content_version for h in hits],
               relevant_document_ids=list(versions), expected_content_versions=versions)
    citations = entry["citations"]
    if not _supported(row, entry):
      observed = "unsupported"
  return dict(language=req.language, name=example.name, expected=example.expected,
              observed=observed, passed=correct(example.expected, observed), citations=citations)


def main():
  from scripts import run_task050_llm_qualification as cli
  generator = cli.build_generator(SimpleNamespace(profile=cli.GUFO, base_url=cli.URL))
  try:
    for topic in ("refund", *TOPICS):
      for language in ("pl", "en"):
        for case in examples(language, topic):
          for reverse in range(1 + int(len(case.request.records) > 1)):
            req = case.request
            if reverse:
              req = replace(req, records=req.records[::-1])
            for scoped in (False, True):
              row = evaluate(replace(case, request=req), generator, scoped)
              print(json.dumps(dict(row, topic=topic, scoped=scoped, reverse=bool(reverse),
                                    scope="development_only")), flush=True)
  finally:
    generator.client.close()


if __name__ == "__main__":
  main()
