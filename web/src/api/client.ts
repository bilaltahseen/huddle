/** Typed access to the Huddle API.
 *
 *  Every type here is drawn from `schema.d.ts`, which is generated from the
 *  API's OpenAPI schema (`npm run gen:api`). Nothing in this file re-declares a
 *  server shape by hand — that is how the two sides drift, and the drift shows
 *  up as a runtime bug in the browser rather than a type error.
 */

import type { components } from './schema';

export type Meeting = components['schemas']['Meeting'];
export type MeetingDetail = components['schemas']['MeetingDetail'];
export type Segment = components['schemas']['Segment'];
export type Speaker = components['schemas']['Speaker'];
export type Job = components['schemas']['Job'];
export type JobAccepted = components['schemas']['JobAccepted'];
export type RecapResponse = components['schemas']['RecapResponse'];
export type MeetingJobs = components['schemas']['MeetingJobs'];
export type Recap = components['schemas']['Recap'];
export type ActionItem = components['schemas']['ActionItem'];

const BASE = '/api';

/** An API failure carrying the server's message, which is written for a person.
 *  `notFound` is separated because a missing recap is a normal state, not an
 *  error to show. */
export class ApiError extends Error {
  readonly status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
    this.name = 'ApiError';
  }
  get notFound(): boolean {
    return this.status === 404;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${BASE}${path}`, init);
  } catch {
    // A dead server and a rejected request must not look the same.
    throw new ApiError(0, 'Could not reach the server. Is the API running on port 8000?');
  }

  if (!response.ok) {
    let message = `Request failed (${response.status}).`;
    try {
      const body = await response.json();
      // FastAPI validation errors use `detail`; ours use `message`.
      if (typeof body?.message === 'string') message = body.message;
      else if (typeof body?.detail === 'string') message = body.detail;
    } catch {
      // Keep the status-code message.
    }
    throw new ApiError(response.status, message);
  }

  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

export const api = {
  listMeetings: () => request<Meeting[]>('/meetings'),

  getMeeting: (id: string) => request<MeetingDetail>(`/meetings/${id}`),

  getJob: (id: string) => request<Job>(`/jobs/${id}`),

  getMeetingJobs: (id: string) => request<MeetingJobs>(`/meetings/${id}/jobs`),

  getRecap: (id: string) => request<RecapResponse>(`/meetings/${id}/recap`),

  regenerateRecap: (id: string) =>
    request<JobAccepted>(`/meetings/${id}/recap`, { method: 'POST' }),

  deleteMeeting: (id: string) => request<void>(`/meetings/${id}`, { method: 'DELETE' }),

  renameSpeaker: (meetingId: string, label: string, displayName: string | null) =>
    request<Speaker>(`/meetings/${meetingId}/speakers/${encodeURIComponent(label)}`, {
      method: 'PATCH',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ display_name: displayName }),
    }),

  upload: (file: File, title?: string) => {
    const form = new FormData();
    form.append('file', file);
    const query = title ? `?title=${encodeURIComponent(title)}` : '';
    return request<JobAccepted>(`/meetings${query}`, { method: 'POST', body: form });
  },

  audioUrl: (id: string) => `${BASE}/meetings/${id}/audio`,
};
