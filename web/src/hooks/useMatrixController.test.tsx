import { act, renderHook } from '@testing-library/react';
import { useMatrixController } from './useMatrixController';
import type { OCRResult } from '../services/api';
import { classifyTask } from '../services/api';
jest.mock('../services/api');

const result: OCRResult = {
  filename: 'tasks.png',
  image_info: { size_bytes: 10, shape: 'unknown' },
  ocr: { extracted_text: 'Escalate\nPlan', raw_tasks_detected: 4, method: 'tesseract' },
  classified_tasks: [
    { text: '  Escalate  ', quadrant: 0, quadrant_name: 'Do Now', confidence: 0.9 },
    { text: '', quadrant: 1, quadrant_name: 'Delegate', confidence: 0.1 },
    { text: 'Plan', quadrant: 2, quadrant_name: 'Schedule', confidence: 0.8 },
    { text: 'Escalate', quadrant: 0, quadrant_name: 'Do Now', confidence: 0.7 },
  ],
  summary: {
    total_tasks: 4,
    quadrant_distribution: {
      counts: { 0: 2, 1: 0, 2: 1, 3: 0 },
      percentages: { 0: 66, 1: 0, 2: 34, 3: 0 },
      quadrant_names: { 0: 'Do Now', 1: 'Delegate', 2: 'Schedule', 3: 'Delete' },
    },
  },
  timestamp: '2026-08-19T00:00:00.000Z',
};

it('deduplicates OCR rows and retries failures with the same per-item idempotency key', async () => {
  const onAddTask = jest
    .fn()
    .mockRejectedValueOnce(new Error('offline'))
    .mockResolvedValue(undefined);
  const { result: hook } = renderHook(() =>
    useMatrixController({
      tasks: [],
      onAddTask,
      onUpdateTask: jest.fn(),
      translate: (key) => key,
    })
  );

  let first!: { imported: number; failed: number };
  await act(async () => {
    first = await hook.current.handleOCRImport(result);
  });
  expect(first).toMatchObject({ imported: 1, failed: 1 });
  expect(onAddTask).toHaveBeenCalledTimes(2);
  expect(onAddTask.mock.calls[0][0]).toEqual({
    title: 'Escalate',
    description: '',
    urgent: true,
    important: true,
  });
  expect(onAddTask.mock.calls[1][0]).toEqual({
    title: 'Plan',
    description: '',
    urgent: false,
    important: true,
  });
  const failedKey = onAddTask.mock.calls[0][1];

  let retried!: { imported: number; failed: number };
  await act(async () => {
    retried = await hook.current.handleOCRImport(result);
  });
  expect(onAddTask).toHaveBeenCalledTimes(3);
  expect(retried).toMatchObject({ imported: 1, failed: 0 });
  expect(onAddTask.mock.calls[2][1]).toBe(failedKey);
});

it('replays a lost acknowledgement once per scan without duplicating persisted rows', async () => {
  const saved = new Map<string, string>();
  let loseReply = true;
  const onAddTask = jest.fn(async ({ title }: { title: string }, key?: string) => {
    saved.set(key!, title);
    if (loseReply) {
      loseReply = false;
      throw new Error('reply lost after commit');
    }
  });
  const { result: hook } = renderHook(() =>
    useMatrixController({
      tasks: [],
      onAddTask,
      onUpdateTask: jest.fn(),
      translate: (key) => key,
    })
  );

  await hook.current.handleOCRImport(result);
  expect([...saved.values()]).toEqual(['Escalate', 'Plan']);
  await hook.current.handleOCRImport(result);
  expect([...saved.values()]).toEqual(['Escalate', 'Plan']);
  expect(onAddTask).toHaveBeenCalledTimes(3);
  loseReply = true;
  await hook.current.handleOCRImport({ ...result });
  await hook.current.handleOCRImport({ ...result });
  expect([...saved.values()]).toEqual(['Escalate', 'Plan', 'Escalate', 'Plan', 'Escalate', 'Plan']);
});

it.each([true, false])(
  'keeps an edited draft intact after a stale classification (success %s)',
  async (success) => {
    const mock = jest.mocked(classifyTask);
    if (success)
      mock.mockResolvedValueOnce({ urgent: true, important: false } as Awaited<
        ReturnType<typeof classifyTask>
      >);
    else mock.mockRejectedValueOnce(new Error('offline'));
    const { result: hook } = renderHook(() =>
      useMatrixController({
        tasks: [],
        onAddTask: jest.fn(),
        onUpdateTask: jest.fn(),
        translate: (key) => key,
      })
    );
    act(() => hook.current.updateNewTaskField('title', 'Original'));
    await act(async () => {
      const pending = hook.current.handleSuggest();
      hook.current.updateNewTaskField('important', true);
      await pending;
    });
    expect(hook.current.newTask).toMatchObject({ urgent: false, important: true });
    expect(hook.current.aiError).toBeNull();
    expect(hook.current.aiLoading).toBe(false);
  }
);

it.each([{ requires_confirmation: true }, { confidence_status: 'low' }])(
  'leaves draft flags untouched on uncertain advice %j',
  async (uncertainty) => {
    jest.mocked(classifyTask).mockResolvedValueOnce({
      urgent: true,
      important: false,
      ...uncertainty,
    } as Awaited<ReturnType<typeof classifyTask>>);
    const { result: hook } = renderHook(() =>
      useMatrixController({
        tasks: [],
        onAddTask: jest.fn(),
        onUpdateTask: jest.fn(),
        translate: (key) => key,
      })
    );
    act(() => hook.current.updateNewTaskField('title', 'Prepare report'));
    act(() => hook.current.updateNewTaskField('important', true));
    await act(async () => hook.current.handleSuggest());
    expect(hook.current.newTask).toMatchObject({ urgent: false, important: true });
    expect(hook.current.review).toEqual({ question: 'context', options: [] });
  }
);
