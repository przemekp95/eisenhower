import { createAiApi, priorityReview } from '@eisenhower/api-client';
import { mobileConfig } from '../config';
import { clearTokens, getAccessToken } from '../authSession';

function getAiApi() {
  return createAiApi(mobileConfig.aiApiUrl, {
    accessToken: getAccessToken,
    onUnauthorized: clearTokens,
  });
}

export async function suggestTaskQuadrant(title, withDescription = false) {
  const data = await getAiApi().classifyTask(title, true);

  return {
    urgent: data.urgent,
    important: data.important,
    source: 'central',
    review: priorityReview(data, { withDescription }),
    requiresConfirmation: data.requires_confirmation === true || data.confidence_status === 'low',
  };
}

export async function analyzeTaskAdvanced(task, language = 'pl', options = {}) {
  return getAiApi().analyzeTask(task, language, options);
}

export async function answerKnowledge(query, language = 'pl', options = {}) {
  return getAiApi().answerKnowledge(query, language, null, 5, options);
}

export async function batchAnalyzeTasks(tasks, options = {}) {
  return getAiApi().batchAnalyzeTasks(tasks, options);
}

export async function fetchAICapabilities() {
  return getAiApi().fetchCapabilities();
}
