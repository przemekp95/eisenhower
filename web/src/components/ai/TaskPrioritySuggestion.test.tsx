import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import TaskPrioritySuggestion from './TaskPrioritySuggestion';
import { LanguageProvider } from '../../i18n/LanguageContext';
import * as api from '../../services/api';

jest.mock('../../services/api');

const mockedApi = jest.mocked(api);

function renderSuggestion(onApply = jest.fn().mockResolvedValue(undefined)) {
  return {
    onApply,
    ...render(
      <LanguageProvider>
        <TaskPrioritySuggestion
          taskTitle="Delegate the incident summary"
          currentUrgent={false}
          currentImportant={true}
          onApply={onApply}
        />
      </LanguageProvider>
    ),
  };
}

describe('TaskPrioritySuggestion', () => {
  beforeEach(() => {
    jest.resetAllMocks();
    localStorage.setItem('eisenhower-language', 'en');
    mockedApi.classifyTask.mockResolvedValue({
      task: 'Delegate the incident summary',
      urgent: true,
      important: false,
      quadrant: 1,
      quadrant_name: 'Delegate',
      confidence: 0.86,
      confidence_status: 'accepted',
      requires_confirmation: false,
      timestamp: new Date().toISOString(),
      method: 'local-minilm',
      local_scores: { 0: 0.1, 1: 0.86, 2: 0.03, 3: 0.01 },
      similar_examples_used: 0,
      top_similar_examples: [],
    });
  });

  it('previews the second choice and waits for explicit confirmation', async () => {
    const { onApply } = renderSuggestion();
    fireEvent.click(screen.getByRole('button', { name: 'Suggest quadrant' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Choose: Do Now' }));
    expect(screen.getByText('Schedule → Do Now')).toBeInTheDocument();
    expect(onApply).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Confirm quadrant change' }));
    await screen.findByRole('status');
    expect(onApply).toHaveBeenCalledWith({ urgent: true, important: true });
    expect(mockedApi.classifyTask).toHaveBeenCalledTimes(1);
  });

  it('keeps descriptions private by default and bounds opted-in context', async () => {
    render(
      <LanguageProvider>
        <TaskPrioritySuggestion
          taskTitle="Plan"
          taskDescription={'x'.repeat(600)}
          dueAt="2020-01-01T10:00:00Z"
          currentUrgent={false}
          currentImportant={false}
          onApply={jest.fn()}
        />
      </LanguageProvider>
    );
    expect(screen.getByText(/past due/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Suggest quadrant' }));
    await screen.findByText('Suggested quadrant: Delegate');
    expect(mockedApi.classifyTask).toHaveBeenLastCalledWith('Plan');
    fireEvent.click(screen.getByRole('checkbox', { name: /include/i }));
    expect(screen.queryByText('Suggested quadrant: Delegate')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Suggest quadrant' }));
    await screen.findByText('Suggested quadrant: Delegate');
    expect(mockedApi.classifyTask).toHaveBeenLastCalledWith('Plan\nContext: ' + 'x'.repeat(486));
  });

  it('resets consent and ignores a pending prediction after the description changes', async () => {
    const content = (description: string) => (
      <LanguageProvider>
        <TaskPrioritySuggestion
          taskTitle="Plan"
          taskDescription={description}
          currentUrgent={false}
          currentImportant={false}
          onApply={jest.fn()}
        />
      </LanguageProvider>
    );
    const view = render(content('Before'));
    fireEvent.click(screen.getByRole('checkbox', { name: /include/i }));
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Suggest quadrant' }));
      view.rerender(content('After'));
    });
    expect(screen.getByRole('checkbox', { name: /include/i })).not.toBeChecked();
    expect(screen.queryByText(/Suggested quadrant/)).not.toBeInTheDocument();
  });

  it('lets the user correct delegation without sending a second request or assigning anyone', async () => {
    const { onApply } = renderSuggestion();
    fireEvent.click(screen.getByRole('button', { name: 'Suggest quadrant' }));
    await screen.findByText('Suggested quadrant: Delegate');
    expect(screen.getByText(/does not assign/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Review quadrant change' }));
    fireEvent.change(screen.getByRole('combobox', { name: 'Final quadrant' }), {
      target: { value: '0' },
    });
    expect(screen.getByText('Schedule → Do Now')).toBeInTheDocument();
    expect(onApply).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Confirm quadrant change' }));
    await screen.findByRole('status');
    expect(onApply).toHaveBeenCalledWith({ urgent: true, important: true });
    expect(mockedApi.classifyTask).toHaveBeenCalledTimes(1);
  });

  it('shows local deadline and delegation status without disclosing either to the classifier', async () => {
    const props = {
      taskTitle: 'Plan',
      currentUrgent: false,
      currentImportant: false,
      onApply: jest.fn(),
      dueAt: new Date(Date.now() + 3600000).toISOString(),
      delegationStatus: 'accepted' as const,
    };
    render(
      <LanguageProvider>
        <TaskPrioritySuggestion {...props} />
      </LanguageProvider>
    );
    expect(screen.getByText(/due within 24 hours/i)).toBeInTheDocument();
    expect(screen.getByText(/Delegation status: Accepted/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Suggest quadrant' }));
    await screen.findByText('Suggested quadrant: Delegate');
    expect(mockedApi.classifyTask).toHaveBeenCalledWith('Plan');
  });

  it('keeps the suggested quadrant staged until the user confirms it', async () => {
    const { onApply } = renderSuggestion();

    fireEvent.click(screen.getByRole('button', { name: 'Suggest quadrant' }));
    await screen.findByText('Suggested quadrant: Delegate');
    expect(onApply).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: 'Review quadrant change' }));
    expect(screen.getByText('Schedule → Delegate')).toBeInTheDocument();
    expect(onApply).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Confirm quadrant change' }));

    await waitFor(() => expect(onApply).toHaveBeenCalledWith({ urgent: true, important: false }));
    expect(screen.getByRole('status')).toHaveTextContent('Task quadrant updated');
  });

  it('warns about low confidence and preserves confirmation after a save failure', async () => {
    mockedApi.classifyTask.mockResolvedValueOnce({
      task: 'Delegate the incident summary',
      urgent: true,
      important: false,
      quadrant: 1,
      quadrant_name: 'Delegate',
      confidence: 0.42,
      confidence_status: 'low',
      requires_confirmation: true,
      timestamp: new Date().toISOString(),
      method: 'local-minilm',
      local_scores: {},
      similar_examples_used: 0,
      top_similar_examples: [],
    });
    const onApply = jest.fn().mockRejectedValue(new Error('revision conflict'));
    renderSuggestion(onApply);

    fireEvent.click(screen.getByRole('button', { name: 'Suggest quadrant' }));
    await screen.findByText(/low confidence/i);
    fireEvent.click(screen.getByRole('button', { name: 'Review quadrant change' }));
    fireEvent.click(screen.getByRole('button', { name: 'Confirm quadrant change' }));

    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent(/could not be updated/i)
    );
    expect(screen.getByRole('button', { name: 'Confirm quadrant change' })).toBeInTheDocument();
  });

  it('reports classifier failure and lets the user cancel a staged change', async () => {
    mockedApi.classifyTask.mockRejectedValueOnce(new Error('offline'));
    const view = renderSuggestion();
    fireEvent.click(screen.getByRole('button', { name: 'Suggest quadrant' }));
    await screen.findByRole('alert');
    expect(screen.getByRole('alert')).toHaveTextContent(/could not be checked/i);

    mockedApi.classifyTask.mockResolvedValueOnce({
      task: 'Changed task',
      urgent: false,
      important: false,
      quadrant: 3,
      quadrant_name: 'Delete',
      confidence: 0.9,
      timestamp: new Date().toISOString(),
      method: 'local-minilm',
      local_scores: {},
      similar_examples_used: 0,
      top_similar_examples: [],
    });
    fireEvent.click(screen.getByRole('button', { name: 'Suggest quadrant' }));
    await screen.findByText('Suggested quadrant: Delete');
    fireEvent.click(screen.getByRole('button', { name: 'Review quadrant change' }));
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByText('Schedule → Delete')).not.toBeInTheDocument();

    view.rerender(
      <LanguageProvider>
        <TaskPrioritySuggestion
          taskTitle=""
          currentUrgent={false}
          currentImportant={false}
          onApply={jest.fn()}
        />
      </LanguageProvider>
    );
    fireEvent.click(screen.getByRole('button', { name: 'Suggest quadrant' }));
  });

  it.each([
    [true, true, 'Do Now → Delegate'],
    [true, false, 'Delegate → Delegate'],
  ])('labels the remaining current quadrant combinations', async (urgent, important, label) => {
    render(
      <LanguageProvider>
        <TaskPrioritySuggestion
          taskTitle="Delegate the incident summary"
          currentUrgent={urgent}
          currentImportant={important}
          onApply={jest.fn()}
        />
      </LanguageProvider>
    );
    fireEvent.click(screen.getByRole('button', { name: 'Suggest quadrant' }));
    await screen.findByText('Suggested quadrant: Delegate');
    fireEvent.click(screen.getByRole('button', { name: 'Review quadrant change' }));
    expect(screen.getByText(label)).toBeInTheDocument();
  });

  it('falls back to a numeric label for an unexpected classifier quadrant', async () => {
    mockedApi.classifyTask.mockResolvedValueOnce({
      task: 'Unexpected',
      urgent: false,
      important: false,
      quadrant: 9,
      quadrant_name: 'Unknown',
      confidence: 0.9,
      timestamp: new Date().toISOString(),
      method: 'local-minilm',
      local_scores: {},
      similar_examples_used: 0,
      top_similar_examples: [],
    } as unknown as api.ClassificationResult);
    renderSuggestion();
    fireEvent.click(screen.getByRole('button', { name: 'Suggest quadrant' }));
    await screen.findByText('Suggested quadrant: 9');
    expect(screen.getByRole('button', { name: 'Review quadrant change' })).toBeDisabled();
  });
});
