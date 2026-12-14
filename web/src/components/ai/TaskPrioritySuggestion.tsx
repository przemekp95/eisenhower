import { useState } from 'react';
import { classifyTask, type ClassificationResult } from '../../services/api';
import { useLanguage } from '../../i18n/LanguageContext';
import { quadrantToTaskState } from '../matrixUtils';
import type { TaskDelegationStatus } from '../../types';

import { priorityReview, suggestionContext } from '@eisenhower/api-client';
import PriorityChoices from './PriorityChoices';

interface TaskPriorityPatch {
  urgent: boolean;
  important: boolean;
}

interface Props {
  taskTitle: string;
  taskDescription?: string;
  dueAt?: string;
  delegationStatus?: TaskDelegationStatus;
  currentUrgent: boolean;
  currentImportant: boolean;
  onApply: (patch: TaskPriorityPatch) => Promise<void> | void;
}

function quadrantFromFlags(urgent: boolean, important: boolean) {
  if (urgent && important) return 0;
  if (urgent) return 1;
  if (important) return 2;
  return 3;
}

export default function TaskPrioritySuggestion(props: Props) {
  const { language } = useLanguage();
  // Scope consent and pending requests to the exact task context being reviewed.
  const key = JSON.stringify([
    language,
    props.taskTitle,
    props.taskDescription,
    props.dueAt,
    props.delegationStatus,
  ]);
  return <PriorityReview key={key} {...props} />;
}

function PriorityReview({
  taskTitle,
  taskDescription = '',
  dueAt,
  delegationStatus,
  currentUrgent,
  currentImportant,
  onApply,
}: Props) {
  const [includeDescription, setIncludeDescription] = useState(false);
  const title = taskTitle.trim();
  const context = suggestionContext(title, taskDescription);
  const [prediction, setPrediction] = useState<ClassificationResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [choice, setChoice] = useState<number | null>(null);
  const [applying, setApplying] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [status, setStatus] = useState<string | null>(null);
  const { t } = useLanguage();
  const remaining = Date.parse(dueAt ?? '') - Date.now();

  const review =
    prediction &&
    priorityReview(prediction, {
      withDescription: includeDescription,
      dueSoon: remaining <= 86400000,
      delegated: ['offered', 'accepted', 'in_progress', 'blocked'].includes(delegationStatus ?? ''),
    });
  const resetSuggestion = () => {
    setPrediction(null);
    setChoice(null);
    setError(null);
    setStatus(null);
  };

  const labels: Record<number, string> = {
    0: t('matrix.do'),
    1: t('matrix.delegate'),
    2: t('matrix.schedule'),
    3: t('matrix.delete'),
  };

  const suggest = async () => {
    setLoading(true);
    resetSuggestion();
    try {
      setPrediction(await classifyTask(includeDescription && context ? context.text : title));
    } catch {
      setError(t('ai.priority.failed'));
    } finally {
      setLoading(false);
    }
  };

  const apply = async (quadrant: number) => {
    setApplying(true);
    setError(null);
    try {
      await onApply(quadrantToTaskState(quadrant));
      setChoice(null);
      setStatus(t('ai.priority.apply.success'));
    } catch {
      setError(t('ai.priority.apply.failed'));
    } finally {
      setApplying(false);
    }
  };

  const currentQuadrant = quadrantFromFlags(currentUrgent, currentImportant);

  return (
    <section className="space-y-3 border-b border-white/10 pb-5" aria-labelledby="priority-title">
      <div>
        <h3 id="priority-title" className="text-base font-semibold text-white">
          {t('ai.priority.title')}
        </h3>
        <p className="mt-1 text-sm leading-6 text-white/60">{t('ai.priority.description')}</p>
      </div>
      {remaining < 0 ? (
        <p className="text-sm text-amber-100">{t('ai.priority.overdue')}</p>
      ) : remaining <= 86400000 ? (
        <p className="text-sm text-amber-100">{t('ai.priority.soon')}</p>
      ) : null}
      {delegationStatus ? (
        <p className="text-sm">
          {t('ai.priority.handoff').replace('{status}', t(`delegation.status.${delegationStatus}`))}
        </p>
      ) : null}
      {context ? (
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={includeDescription}
            disabled={loading || applying}
            onChange={(event) => {
              setIncludeDescription(event.target.checked);
              resetSuggestion();
            }}
          />
          {t('ai.priority.include')}
        </label>
      ) : null}
      <button
        type="button"
        onClick={() => void suggest()}
        disabled={loading || applying || !title}
        className="rounded-full border border-white/15 px-4 py-2 text-sm font-semibold text-white transition hover:bg-white/8 disabled:cursor-wait disabled:opacity-50"
      >
        {loading ? t('ai.suggesting') : t('ai.suggest')}
      </button>
      {prediction ? (
        <div className="space-y-3 border-l-2 border-cyan-200/30 pl-4">
          <p className="text-sm font-medium text-white">
            {t('ai.priority.suggested').replace(
              '{quadrant}',
              labels[prediction.quadrant] ?? String(prediction.quadrant)
            )}
          </p>
          {prediction.requires_confirmation || prediction.confidence_status === 'low' ? (
            <p className="text-sm text-amber-100">{t('ai.priority.lowConfidence')}</p>
          ) : null}
          {prediction.quadrant === 1 ? (
            <p className="text-sm text-white/75">{t('ai.priority.delegate')}</p>
          ) : null}
          {review && choice === null ? (
            <PriorityChoices review={review} disabled={applying} onChoose={setChoice} />
          ) : null}
          {choice === null ? (
            <button
              type="button"
              disabled={!labels[prediction.quadrant]}
              onClick={() => {
                setStatus(null);
                setChoice(prediction.quadrant);
              }}
              className="rounded-full border border-cyan-200/30 px-4 py-2 text-sm font-semibold text-cyan-100 transition hover:bg-cyan-200/10"
            >
              {t('ai.priority.apply.open')}
            </button>
          ) : (
            <div className="space-y-3">
              <label className="flex flex-wrap items-center gap-2 text-sm text-white">
                {t('ai.priority.choice')}
                <select
                  className="rounded border border-white/30 bg-slate-950 px-2 py-1"
                  value={choice}
                  disabled={applying}
                  onChange={(event) => setChoice(Number(event.target.value))}
                >
                  {Object.entries(labels).map(([id, label]) => (
                    <option key={id} value={id}>
                      {label}
                    </option>
                  ))}
                </select>
              </label>
              <p className="text-sm text-white">
                {labels[currentQuadrant]} → {labels[choice]}
              </p>
              <p className="text-xs leading-5 text-white/55">{t('ai.priority.apply.help')}</p>
              <div className="flex flex-wrap gap-2">
                <button
                  type="button"
                  onClick={() => void apply(choice)}
                  disabled={applying}
                  className="rounded-full bg-cyan-200 px-4 py-2 text-sm font-semibold text-slate-950 transition hover:bg-cyan-100 disabled:cursor-wait disabled:opacity-50"
                >
                  {applying ? t('ai.priority.apply.applying') : t('ai.priority.apply.confirm')}
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setChoice(null);
                    setError(null);
                  }}
                  disabled={applying}
                  className="rounded-full border border-white/15 px-4 py-2 text-sm text-white/80 transition hover:bg-white/8 disabled:opacity-50"
                >
                  {t('common.cancel')}
                </button>
              </div>
            </div>
          )}
        </div>
      ) : null}
      {error ? (
        <p role="alert" className="text-sm text-red-200">
          {error}
        </p>
      ) : null}
      {status ? (
        <p role="status" className="text-sm text-emerald-200">
          {status}
        </p>
      ) : null}
    </section>
  );
}
