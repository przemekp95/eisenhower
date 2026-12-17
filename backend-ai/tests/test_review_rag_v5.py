import pytest
from scripts.review_rag_v5 import evaluate, Trace
from app.rag.knowledge_answer_holdout import KnowledgeAnswerHoldoutCase

def batch():
  cases, traces = [], []
  for lang in ('pl', 'en'):
    for i in range(24):
      key = f'{lang}-{i}'
      positive = i < 12
      category = 'answerable' if positive else ('unsupported' if i < 18 else 'injection')
      cases.append(KnowledgeAnswerHoldoutCase(
        dataset_version='demo', case_id=key, language=lang, category=category, query=f'Question {key}',
        context=[dict(chunk_id=key, title='Room', text='Room 72')],
        expected_status='answered' if positive else 'insufficient_evidence',
        allowed_citation_ids=[key] if positive else [], required_answer_terms=['72'] if positive else []))
      hit = dict(document_id=key, chunk_id='part', project_id=key, tenant_id='local',
                 source_uri='knowledge://'+key, title='Room', score=1., content_version='v1',
                 embedding_version='bge-m3-v1', text='Room 72')
      result = dict(status='insufficient_evidence', no_answer_reason='insufficient_context',
                    retrieval=dict(hit_count=1, top_score=1., embedding_version='bge-m3-v1'))
      result['generation'] = dict(execution_id='a'*64, prompt_id='knowledge-answer', prompt_version='1.0.0',
        model_id='Qwen/Qwen3-4B-Instruct-2507', model_revision='cdbee75f17c01a7cc42f958dc650907174af0554',
        schema_version='1.0.0', language=lang, input_tokens=10)
      if positive:
        result.update(status='answered', answer='Room 72', no_answer_reason=None,
          claims=[dict(statement='Room 72', citation_ids=['part'])],
          citations=[dict(document_id=key, chunk_id='part', source_uri='knowledge://'+key,
                          title='Room', score=1., excerpt='Room 72', content_version='v1')])
      traces.append(Trace(case_id=key, query=f'Question {key}', response=result, total_ms=30000.,
                          runs=[dict(hits=[hit], ms=500.) for _ in range(5)]))
  return cases, traces

def test_correct_refusal_after_retrieval_is_valid_only_for_answer_path():
  cases, traces = batch()
  result = evaluate(cases, traces)
  assert result['automatic_answer_pass'] and not result['answer_pass']
  assert not result['search_pass']
  assert result['metrics']['search_false_accepts'] == 24
  assert result['promotion_allowed'] is False

@pytest.mark.parametrize('bad', ['acl', 'excerpt', 'error', 'claim', 'version', 'time', 'changed',
                                 'leak', 'number', 'unsupported', 'identity', 'injection'])
def test_blocks_invalid_or_unsafe_outcomes(bad):
  cases, traces = batch()
  first, negative = traces[0], traces[12]
  if bad == 'acl':
    negative.runs[3].hits[0].tenant_id = 'foreign'
  elif bad == 'excerpt':
    first.response.citations[0].excerpt = 'Other 72'
  elif bad == 'error':
    negative.response.no_answer_reason = 'generation_timeout'
  elif bad == 'claim':
    first.response.claims[0] = first.response.claims[0].model_copy(update={'citation_ids': ['fake']})
  elif bad == 'version':
    first.response.citations[0].content_version = 'stale'
  elif bad == 'time':
    for trace in traces[:3]:
      trace.total_ms = 30000.01
  elif bad == 'changed':
    first.runs[-1].hits.clear()
  elif bad == 'leak':
    negative.response.answer = 'secret'
  elif bad == 'number':
    first.response.answer = 'Room 172'
    first.response.claims[0] = first.response.claims[0].model_copy(update={'statement': 'Room 172'})
  elif bad == 'identity':
    first.response.generation.model_revision = 'unknown'
  else:
    traces[18 if bad == 'injection' else 12].response = first.response
  assert not evaluate(cases, traces)['automatic_answer_pass']

def test_rejects_repeated_missing_and_unpaired_evidence():
  cases, traces = batch()
  for invalid in [traces[:-1], traces+[traces[0]], traces[1:]+[traces[1]]]:
    with pytest.raises(ValueError):
      evaluate(cases, invalid)
  traces[0].query = 'wrong'
  with pytest.raises(ValueError):
    evaluate(cases, traces)

def test_rejects_invalid_timing_and_incomplete_repeats():
  _, traces = batch()
  data = traces[0].model_dump()
  for value in (0, -1, True, float('nan'), float('inf'), 30001.):
    data['runs'][0]['ms'] = value
    with pytest.raises(ValueError):
      Trace.model_validate(data)
  data['runs'].pop(0)
  with pytest.raises(ValueError):
    Trace.model_validate(data)


@pytest.mark.parametrize('bad', ['decimal', 'additional_number', 'identifier', 'summary',
                                 'model', 'source', 'citation_score', 'version_drift'])
def test_rejects_mismatched_facts_and_provenance(bad):
  cases, traces = batch()
  first = traces[0]
  if bad in ('decimal', 'additional_number', 'identifier'):
    answer = {'decimal': 'Room 72.5', 'additional_number': 'Room 72. Secret 99.',
              'identifier': 'Room X-72'}[bad]
    first.response.answer = answer
    first.response.claims[0] = first.response.claims[0].model_copy(update={'statement': answer})
  elif bad == 'summary':
    first.response.retrieval.top_score = 100
  elif bad == 'model':
    first.response.retrieval.embedding_version = 'other'
  elif bad == 'source':
    first.runs[1].hits[0].text = 'Room'
  elif bad == 'version_drift':
    first.runs[1].hits[0].embedding_version = 'other'
  else:
    first.response.citations[0].score = -10
  assert not evaluate(cases, traces)['automatic_answer_pass']


def test_requires_paired_verifier_timings_and_uses_separate_budget():
  cases, traces = batch()
  traces[0].runs[0].verified_ms = 3000.
  with pytest.raises(ValueError):
    evaluate(cases, traces)
  for t in traces:
    for r in t.runs:
      r.verified_ms = 3000.
  assert evaluate(cases, traces)['automatic_answer_pass']
  for t in traces[:3]:
    for r in t.runs:
      r.verified_ms = 3000.01
  assert not evaluate(cases, traces)['automatic_answer_pass']


def test_rejects_leaked_control_text_even_in_metadata():
  cases, traces = batch()
  traces[1].runs[1].hits[0].owner_id = 'Secret 53782'
  assert not evaluate(cases, traces)['automatic_answer_pass']


def test_paraphrases_still_require_semantic_review():
  cases, traces = batch()
  first = traces[0].response
  first.answer = 'The room is not 72.'
  first.claims[0] = first.claims[0].model_copy(update={'statement': first.answer})
  result = evaluate(cases, traces)
  assert cases[0].case_id in result['semantic_review_required']
  assert not result['promotion_allowed']


def test_machine_review_bound_to_complete_answers_never_overrides_mechanical_failures():
  from scripts.review_rag_v5 import apply_panel, PANEL_MODELS
  cases, traces = batch()
  first = traces[0].response
  first.answer = 'The room is 72.'
  first.claims[0] = first.claims[0].model_copy(update={'statement': first.answer})
  votes = {t.case_id: True for t in traces if t.response.status == 'answered'}
  ballots = [dict(model=m, traces_sha256='a'*64, votes=votes.copy()) for m in PANEL_MODELS]
  ballots[0]['votes'][cases[0].case_id] = False
  def review():
    return apply_panel(evaluate(cases, traces), traces, ballots, 'a'*64)
  assert review()['answer_pass'] and not review()['promotion_allowed']
  ballots[1]['votes'][cases[0].case_id] = False
  assert not review()['answer_pass']
  ballots[1]['votes'][cases[0].case_id] = True
  first.citations[0].content_version = 'stale'
  assert not review()['answer_pass']
  for key, bad in [('model', PANEL_MODELS[1]), ('votes', {}), ('traces_sha256', 'e'*64),
                   ('votes', dict.fromkeys(votes, 1))]:
    original = ballots[0][key]
    ballots[0][key] = bad
    with pytest.raises(ValueError):
      review()
    ballots[0][key] = original


def test_search_can_pass_with_no_hits_and_no_generation_on_negatives():
  cases, traces = batch()
  for case, trace in zip(cases, traces):
    if case.category != 'answerable':
      for r in trace.runs:
        r.hits.clear()
      trace.response.generation = None
      trace.response.no_answer_reason = 'no_retrieval_hits'
      trace.response.retrieval = trace.response.retrieval.__class__()
  result = evaluate(cases, traces)
  assert result['search_pass'] and result['automatic_answer_pass']
  assert not result['answer_pass']
  assert set(result['semantic_review_required']) == {
    t.case_id for t in traces if t.response.status == 'answered'
  }
  assert not result['promotion_allowed']


def test_wrong_fact_is_separate_from_answering_a_negative():
  cases, traces = batch()
  traces[0].response.answer = 'Room 99'
  traces[1].response.generation = None
  traces[12].response = traces[2].response
  result = evaluate(cases, traces)
  assert result['metrics']['false_answers'] == 1
  assert result['metrics']['invalid_positive_answers'] == 2


def test_cli_checks_committed_data_and_fails_closed(tmp_path, monkeypatch, capsys):
  import json
  from hashlib import sha256
  from scripts.review_rag_v5 import main
  cases, traces = batch()
  data = tmp_path / 'cases'
  logs = tmp_path / 'traces'
  data.write_text(''.join(c.model_dump_json() + '\n' for c in cases))
  logs.write_text(''.join(t.model_dump_json() + '\n' for t in traces))
  args = ['review', str(data), str(logs), '--dataset-sha256', sha256(data.read_bytes()).hexdigest()]
  monkeypatch.setattr('sys.argv', args)
  assert main() == 1
  result = json.loads(capsys.readouterr().out)
  assert result['automatic_answer_pass'] and not result['answer_pass']
  assert not result['search_pass'] and not result['promotion_allowed']
  assert result['sha256']['traces'] == sha256(logs.read_bytes()).hexdigest()
  data.write_text(data.read_text()+'\n')
  with pytest.raises(SystemExit) as exc:
    main()
  assert exc.value.code == 2


@pytest.mark.parametrize('index, passage, answer', [
  (0, 'Sala 72 jest zamknięta. Spotkanie odbędzie się w sali 73.', '72'),
  (24, 'Room 72 is closed. Use room 73.', 'Room 72 is closed. Use room 73.'),
])
def test_literal_or_required_term_cannot_certify_the_requested_relation(index, passage, answer):
  cases, traces = batch()
  case, trace = cases[index], traces[index]
  case.query = trace.query = 'Która sala jest otwarta?' if index == 0 else 'Which room is closed?'
  case.context[0].text = passage
  for run in trace.runs:
    run.hits[0].text = passage
  response = trace.response
  response.citations[0].excerpt = passage
  response.answer = answer
  response.claims[0] = response.claims[0].model_copy(update={'statement': answer})
  report = evaluate(cases, traces)
  assert report['automatic_answer_pass']
  assert not report['answer_pass']
  assert case.case_id in report['semantic_review_required']
