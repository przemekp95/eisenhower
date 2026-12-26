import type { PriorityReview, Quadrant } from '@eisenhower/api-client';
import { useLanguage } from '../../i18n/LanguageContext';

export default function PriorityChoices({
  review,
  disabled,
  onChoose,
}: {
  review: PriorityReview;
  disabled: boolean;
  onChoose: (choice: Quadrant) => void;
}) {
  const { t } = useLanguage();
  return (
    <fieldset
      className="relative col-span-2 space-y-2 rounded-2xl border border-cyan-200/20 bg-cyan-950/30 p-3"
      disabled={disabled}
    >
      <legend className="px-1 text-sm font-semibold text-cyan-100">
        {t(`ai.review.${review.question}`)}
      </legend>
      {review.options.length > 0 ? (
        <>
          <div className="flex flex-wrap gap-2">
            {review.options.map(({ value, key }) => (
              <button
                key={value}
                type="button"
                className="min-h-11 rounded-full border border-white/25 px-4 text-sm text-white hover:bg-white/10"
                onClick={() => onChoose(value)}
              >
                {t('ai.review.choose').replace('{label}', t(`matrix.${key}`))}
              </button>
            ))}
          </div>
          <p className="text-xs text-white/75">{t('ai.review.more')}</p>
        </>
      ) : null}
    </fieldset>
  );
}
