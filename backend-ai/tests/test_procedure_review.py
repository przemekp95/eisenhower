"""Equivalent requests and additional constraints must not be conflated."""
import pytest

from app.rag.procedure_scope import procedure_matches


@pytest.mark.parametrize(("title", "general", "specific"), [
  ("weryfikacja podpisu", "jakie zasady obowiazuja, kiedy sprawdzam podpis?",
   "kiedy nalezy sprawdzic podpis?"),
  ("weryfikacja podpisu", "jakie wymogi proceduralne obowiazuja, kiedy potwierdzamy autentycznosc podpisu?",
   "jakie wymogi obowiazuja i kiedy musze sprawdzic podpis?"),
  ("backup restoration", "what is required when bringing my files back from a backup?",
   "how do i bring my files back without a backup?"),
])
def test_conditional_clause_is_not_a_deadline(title, general, specific):
  assert procedure_matches(general, title)
  assert not procedure_matches(specific, title)


@pytest.mark.parametrize("missing", ["same_operation", "same_scope", "covers_request"])
def test_procedure_review_requires_each_decision(missing):
  from app.rag.gufo_sufficiency import ProcedureReview
  flags = dict(same_operation=True, same_scope=True, covers_request=True)
  assert ProcedureReview(**flags).sufficient
  flags[missing] = False
  assert not ProcedureReview(**flags).sufficient
  with pytest.raises(ValueError):
    ProcedureReview.model_validate({**flags, missing: "false"})
  del flags[missing]
  with pytest.raises(ValueError):
    ProcedureReview.model_validate(flags)


@pytest.mark.parametrize(("question", "record", "expected"), [
  ("Jak wznowić kolejkę wydruku?", "Wznowienie kolejki wymaga zgody.", False),
  ("Jak wznowić kolejkę wydruku?", "Kolejka wydruku wymaga zgody.", True),
  ("How to resume the printer queue?", "Resuming printing requires approval.", True),
  ("How to recover the backup password?", "Backup restoration requires approval.", False),
  ("How to check a signature?", "Signature verification requires approval.", True),
])
def test_domain_must_be_grounded_in_citation(question, record, expected):
  from app.rag.subject_scope import citation_covers_subject
  assert citation_covers_subject(question, record) is expected
