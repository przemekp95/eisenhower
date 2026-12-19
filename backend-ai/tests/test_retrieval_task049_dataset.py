from collections import Counter
import json
import re

import pytest

from app.rag.task049_evaluation import (
  assert_no_query_overlap,
  generate_dataset,
  generate_task050_development_dataset,
  seed_commitment,
)


def test_task049_dataset_is_deterministic_balanced_and_synthetic():
  seed = bytes.fromhex("11" * 32)

  first = generate_dataset(seed, split="calibration")
  second = generate_dataset(seed, split="calibration")

  assert first == second
  assert len(first.cases) == 96
  assert Counter(case.language for case in first.cases) == {"pl": 48, "en": 48}
  assert Counter(case.split for case in first.cases) == {"train": 96}
  assert Counter(tag for case in first.cases for tag in case.tags if tag.startswith("category:")) == {
    "category:exact-id": 16,
    "category:paraphrase": 16,
    "category:lexical-confusable": 16,
    "category:multi-document": 16,
    "category:no-answer-domain": 8,
    "category:no-answer-project": 8,
    "category:no-answer-tenant": 8,
    "category:no-answer-stale": 8,
  }
  assert all(document.source_uri.startswith("https://docs.invalid/") for document in first.documents)
  assert all("eisenhower" not in case.task.casefold() for case in first.cases)
  paraphrases = [case for case in first.cases if "category:paraphrase" in case.tags]
  assert all("orion-" not in case.task.casefold() for case in paraphrases)
  assert {case.dataset_version for case in first.cases} == {"task049-synthetic-calibration-v2"}


def test_task049_validation_seed_changes_every_identity_and_maps_to_dev():
  calibration = generate_dataset(bytes.fromhex("22" * 32), split="calibration")
  validation = generate_dataset(bytes.fromhex("33" * 32), split="validation")

  assert {case.case_id for case in calibration.cases}.isdisjoint(
    case.case_id for case in validation.cases
  )
  assert {document.document_id for document in calibration.documents}.isdisjoint(
    document.document_id for document in validation.documents
  )
  assert Counter(case.split for case in validation.cases) == {"dev": 96}


def test_task050_development_adds_balanced_unstructured_no_answer_hard_negatives():
  dataset = generate_task050_development_dataset(bytes.fromhex("44" * 32))

  assert len(dataset.cases) == 104
  assert Counter(case.language for case in dataset.cases) == {"pl": 52, "en": 52}
  assert Counter(case.answerability for case in dataset.cases) == {
    "answerable": 64,
    "no_answer": 40,
  }
  hard_negatives = [
    case for case in dataset.cases
    if "category:no-answer-unstructured" in case.tags
  ]
  assert len(hard_negatives) == 8
  assert all(case.split == "dev" for case in dataset.cases)
  assert all(case.dataset_version == "task050-development-v1" for case in dataset.cases)
  assert all(not case.relevant_document_ids for case in hard_negatives)


def test_task049_seed_commitment_and_query_overlap_guard(tmp_path):
  seed = bytes.fromhex("44" * 32)
  dataset = generate_dataset(seed, split="calibration")
  prior = tmp_path / "prior.jsonl"
  prior.write_text(json.dumps({"task": dataset.cases[0].task}) + "\n", encoding="utf-8")

  assert seed_commitment(seed) == "bb391415c05e39d77ca17381d3be3f7d0cd5e5332e5a579311adaa0aa62106e9"
  with pytest.raises(ValueError, match="query overlap"):
    assert_no_query_overlap(dataset.cases, [prior])


def test_task049_dataset_rejects_short_seed_and_unknown_split():
  with pytest.raises(ValueError, match="32 bytes"):
    generate_dataset(b"short", split="calibration")
  with pytest.raises(ValueError, match="split"):
    generate_dataset(bytes.fromhex("55" * 32), split="holdout")


def _concept_of(case, documents):
  pattern = re.compile(r"^(?:Moduł|Module) Orion-[0-9a-f]+: (.+?) (?:wymaga|requires) ", re.M)
  match = pattern.search(next(d.text for d in documents if d.document_id == case.relevant_document_ids[0]))
  return match.group(1) if match else None


def test_packet_pairing_keeps_paraphrase_questions_with_their_concept_documents():
  from app.rag.task049_evaluation import freeze_qualification_packet

  prior_seed = bytes.fromhex("11" * 32)
  new_seed = bytes.fromhex("22" * 32)
  prior = generate_task050_development_dataset(prior_seed)
  documents = {d.document_id: d for d in prior.documents}
  frozen = {}
  for case in prior.cases:
    if "category:paraphrase" in case.tags:
      frozen[case.case_id] = {
        "concept": _concept_of(case, prior.documents),
        "language": case.language, "task": case.task,
        "tags": ["category:paraphrase"],
      }
    elif "category:no-answer-unstructured" in case.tags:
      frozen[case.case_id] = {
        "language": case.language, "task": case.task,
        "tags": ["category:no-answer-unstructured"],
      }

  packet = freeze_qualification_packet(new_seed, frozen)
  new_dataset = generate_task050_development_dataset(new_seed)
  by_id = {c.case_id: c for c in new_dataset.cases}
  assert {row["case_id"] for row in packet} == {
    c.case_id for c in new_dataset.cases
    if {"category:paraphrase", "category:no-answer-unstructured"}.intersection(c.tags)
  }
  for row in packet:
    case = by_id[row["case_id"]]
    if "category:paraphrase" not in case.tags:
      continue
    concept = _concept_of(case, new_dataset.documents)
    source = frozen[next(cid for cid, v in frozen.items() if v["task"] == row["task"])]
    assert concept == source["concept"], (row["case_id"], concept, source)


def test_packet_pairing_rejects_missing_concept_anchor():
  from app.rag.task049_evaluation import freeze_qualification_packet

  prior_seed = bytes.fromhex("11" * 32)
  new_seed = bytes.fromhex("22" * 32)
  prior = generate_task050_development_dataset(prior_seed)
  frozen = {
    c.case_id: {"concept": None, "language": c.language, "task": c.task,
                "tags": ["category:paraphrase"]}
    for c in prior.cases if "category:paraphrase" in c.tags
  }
  for c in prior.cases:
    if "category:no-answer-unstructured" in c.tags:
      frozen[c.case_id] = {"language": c.language, "task": c.task,
                           "tags": ["category:no-answer-unstructured"]}
  with pytest.raises(ValueError, match="concept"):
    freeze_qualification_packet(new_seed, frozen)


def test_packet_pairing_rejects_duplicate_frozen_questions():
  from app.rag.task049_evaluation import freeze_qualification_packet

  prior_seed = bytes.fromhex("11" * 32)
  new_seed = bytes.fromhex("22" * 32)
  prior = generate_task050_development_dataset(prior_seed)
  frozen = {}
  for case in prior.cases:
    if "category:paraphrase" in case.tags:
      frozen[case.case_id] = {
        "concept": _concept_of(case, prior.documents),
        "language": case.language, "task": case.task,
        "tags": ["category:paraphrase"],
      }
    elif "category:no-answer-unstructured" in case.tags:
      frozen[case.case_id] = {
        "language": case.language, "task": case.task,
        "tags": ["category:no-answer-unstructured"],
      }
  paraphrases = [cid for cid, row in frozen.items() if "category:paraphrase" in row["tags"]]
  frozen[paraphrases[1]]["task"] = frozen[paraphrases[0]]["task"]
  with pytest.raises(ValueError, match="Duplicate"):
    freeze_qualification_packet(new_seed, frozen)


def test_packet_pairing_keeps_no_answer_questions_in_their_own_language():
  from app.rag.task049_evaluation import freeze_qualification_packet

  prior_seed = bytes.fromhex("11" * 32)
  new_seed = bytes.fromhex("22" * 32)
  prior = generate_task050_development_dataset(prior_seed)
  documents = {d.document_id: d for d in prior.documents}
  frozen = {}
  for case in prior.cases:
    if "category:paraphrase" in case.tags:
      frozen[case.case_id] = {
        "concept": _concept_of(case, prior.documents),
        "language": case.language, "task": case.task,
        "tags": ["category:paraphrase"],
      }
    elif "category:no-answer-unstructured" in case.tags:
      frozen[case.case_id] = {
        "language": case.language, "task": case.task,
        "tags": ["category:no-answer-unstructured"],
      }

  packet = freeze_qualification_packet(new_seed, frozen)
  new_dataset = generate_task050_development_dataset(new_seed)
  by_id = {c.case_id: c for c in new_dataset.cases}
  language_by_task = {entry["task"]: entry["language"] for entry in frozen.values()}
  for row in packet:
    case = by_id[row["case_id"]]
    source_lang = language_by_task[row["task"]]
    assert case.language == source_lang, (row["case_id"], case.language, source_lang)
  assigned = {c.language for c in new_dataset.cases
              if "category:no-answer-unstructured" in c.tags}
  assert assigned == {"pl", "en"}
  # bijection: each frozen question used exactly once, per-language counts match
  assigned_tasks = [row["task"] for row in packet]
  assert sorted(assigned_tasks) == sorted(entry["task"] for entry in frozen.values())


def test_packet_pairing_rejects_unbalanced_no_answer_languages():
  from app.rag.task049_evaluation import freeze_qualification_packet

  prior_seed = bytes.fromhex("11" * 32)
  new_seed = bytes.fromhex("22" * 32)
  prior = generate_task050_development_dataset(prior_seed)
  frozen = {}
  for case in prior.cases:
    if "category:paraphrase" in case.tags:
      frozen[case.case_id] = {
        "concept": _concept_of(case, prior.documents),
        "language": case.language, "task": case.task,
        "tags": ["category:paraphrase"],
      }
  for case in prior.cases:
    if "category:no-answer-unstructured" in case.tags:
      # mislabel every entry as pl -> per-language cardinality cannot match
      frozen[case.case_id] = {
        "language": "pl", "task": case.task,
        "tags": ["category:no-answer-unstructured"],
      }
  with pytest.raises(ValueError, match="language counts"):
    freeze_qualification_packet(new_seed, frozen)


def test_unbound_dev_documents_preserve_the_existing_serialization():
  from app.rag.task049_evaluation import serialize_documents
  dataset = generate_task050_development_dataset(bytes.fromhex("44"*32))
  assert '"module_id"' not in serialize_documents(dataset.documents)
