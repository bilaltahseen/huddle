import { useEffect, useState } from 'react';
import { api, ApiError, type Job } from './api/client';

/** Polls a job until it reaches a terminal state.
 *
 *  Transcription of a real recording takes minutes, so this is the only honest
 *  source of "how far along is it" — the UI shows this progress, never a
 *  spinner that implies work is happening when it may have failed.
 */
export function useJob(jobId: string | null, intervalMs = 1500) {
  const [job, setJob] = useState<Job | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!jobId) {
      setJob(null);
      setError(null);
      return;
    }

    let cancelled = false;
    let timer: number | undefined;

    async function poll() {
      try {
        const next = await api.getJob(jobId!);
        if (cancelled) return;
        setJob(next);
        setError(null);
        if (next.status === 'done' || next.status === 'failed') return;
      } catch (err) {
        if (cancelled) return;
        setError(err instanceof ApiError ? err.message : 'Lost track of this job.');
      }
      timer = window.setTimeout(poll, intervalMs);
    }

    poll();
    return () => {
      cancelled = true;
      if (timer) window.clearTimeout(timer);
    };
  }, [jobId, intervalMs]);

  return { job, error };
}
