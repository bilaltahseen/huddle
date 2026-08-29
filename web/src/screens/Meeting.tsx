import { useCallback, useEffect, useRef, useState } from 'react';
import {
  api,
  ApiError,
  type MeetingDetail,
  type MeetingJobs,
  type Recap,
} from '../api/client';
import { formatDate, formatTime } from '../format';
import { useJob } from '../useJob';
import RecapPanel from './RecapPanel';

type Tab = 'transcript' | 'clean';
type Props = { meetingId: string; onBack: () => void };

export default function Meeting({ meetingId, onBack }: Props) {
  const [meeting, setMeeting] = useState<MeetingDetail | null>(null);
  const [jobs, setJobs] = useState<MeetingJobs | null>(null);
  const [recap, setRecap] = useState<Recap | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<Tab>('transcript');
  const [currentMs, setCurrentMs] = useState(0);
  const [playing, setPlaying] = useState(false);
  const audioRef = useRef<HTMLAudioElement>(null);

  const transcribeJob = jobs?.transcribe ?? null;
  const recapJob = jobs?.recap ?? null;
  const transcribing = transcribeJob?.status === 'queued' || transcribeJob?.status === 'running';
  const recapping = recapJob?.status === 'queued' || recapJob?.status === 'running';

  // Follow whichever job is still moving; polling stops on its own at a
  // terminal state.
  const watchedJobId = transcribing ? transcribeJob!.id : recapping ? recapJob!.id : null;
  const { job: watched } = useJob(watchedJobId);

  const load = useCallback(async () => {
    try {
      const [detail, jobState] = await Promise.all([
        api.getMeeting(meetingId),
        api.getMeetingJobs(meetingId),
      ]);
      setMeeting(detail);
      setJobs(jobState);
      setError(null);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Could not load this meeting.');
    }
  }, [meetingId]);

  useEffect(() => {
    load();
  }, [load]);

  // When the watched job finishes, pull the results it produced.
  useEffect(() => {
    if (!watched || (watched.status !== 'done' && watched.status !== 'failed')) return;
    load();
    if (watched.kind === 'recap' && watched.status === 'done') {
      api
        .getRecap(meetingId)
        .then((r) => setRecap(r.recap))
        .catch(() => undefined);
    }
  }, [watched?.id, watched?.status, load, meetingId]);

  // A recap written before this page opened is fetched once, on load.
  useEffect(() => {
    api
      .getRecap(meetingId)
      .then((r) => setRecap(r.recap))
      .catch((err) => {
        // 404 is the normal "not written yet" state, not an error to show.
        if (!(err instanceof ApiError && err.notFound)) {
          setError(err instanceof ApiError ? err.message : 'Could not load the recap.');
        }
      });
  }, [meetingId]);

  function seekTo(ms: number) {
    setCurrentMs(ms);
    const audio = audioRef.current;
    if (!audio) return;
    audio.currentTime = ms / 1000;
    audio.play().then(() => setPlaying(true)).catch(() => undefined);
  }

  async function rename(label: string, current: string | null) {
    const next = window.prompt(`Name for ${current || label}`, current ?? '');
    if (next === null) return;
    try {
      await api.renameSpeaker(meetingId, label, next.trim() || null);
      await load();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Could not rename that speaker.');
    }
  }

  async function regenerateRecap() {
    try {
      await api.regenerateRecap(meetingId);
      setRecap(null);
      await load();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Could not start a new recap.');
    }
  }

  if (error && !meeting) {
    return (
      <div className="centered-state">
        <p className="error-text">{error}</p>
        <button className="btn btn-secondary" onClick={onBack}>Back to meetings</button>
      </div>
    );
  }

  if (!meeting) return <div className="centered-state"><p className="muted-text">Loading…</p></div>;

  // The generated types mark these optional (Pydantic list defaults are not
  // "required" in the OpenAPI schema), so normalise once here.
  const segments = meeting.segments ?? [];
  const speakers = meeting.speakers ?? [];
  const names = new Map(speakers.map((s) => [s.label, s.display_name]));
  const speakerCount = speakers.length;
  const activeSegment = [...segments].reverse().find((s) => s.start_ms <= currentMs) ?? null;
  const progressPct = meeting.duration_ms ? (currentMs / meeting.duration_ms) * 100 : 0;

  return (
    <>
      <header className="topbar">
        <button className="btn-link" onClick={onBack}>Meetings</button>
        <span className="topbar-divider" />
        <h1 className="meeting-title">{meeting.title}</h1>
        <div className="topbar-actions">
          <button className="btn btn-secondary" onClick={regenerateRecap} disabled={recapping}>
            {recapping ? 'Writing recap…' : 'Rewrite recap'}
          </button>
        </div>
      </header>

      <div className="layout">
        <main>
          <div className="meta">
            {meeting.duration_ms ? <span>{formatTime(meeting.duration_ms)}</span> : null}
            <span>{formatDate(meeting.created_at)}</span>
            <span>{speakerCount} {speakerCount === 1 ? 'speaker' : 'speakers'}</span>
          </div>

          {transcribing || transcribeJob?.status === 'failed' ? (
            <JobState job={watched ?? transcribeJob} />
          ) : null}

          {segments.length > 0 && (
            <>
              <div className="tabs" role="tablist">
                <button
                  className="tab" role="tab" aria-selected={tab === 'transcript'}
                  onClick={() => setTab('transcript')}
                >
                  Transcript
                </button>
                <button
                  className="tab" role="tab" aria-selected={tab === 'clean'}
                  onClick={() => setTab('clean')}
                  disabled={!meeting.clean_text}
                  title={meeting.clean_text ? undefined : 'No cleaned pass for this meeting'}
                >
                  Clean read
                </button>
              </div>

              {tab === 'transcript' ? (
                <>
                  {speakerCount > 3 && (
                    <p className="notice">
                      Diarization is experimental above 3 speakers. Check the labels
                      before sending.
                    </p>
                  )}
                  <div className="transcript">
                    {segments.map((segment) => {
                      const isActive = activeSegment?.id === segment.id;
                      const display = names.get(segment.speaker_label) || segment.speaker_label;
                      return (
                        <button
                          key={segment.id}
                          className="turn"
                          data-active={isActive}
                          onClick={() => seekTo(segment.start_ms)}
                        >
                          <span className="turn-gutter">
                            <span className="turn-time">{formatTime(segment.start_ms)}</span>
                            <span className="turn-rail" />
                            {isActive ? <span className="playhead" /> : <span className="turn-tick" />}
                          </span>
                          <span className="turn-body">
                            <span className="turn-label">
                              {display}
                              <span
                                className="rename"
                                role="button"
                                tabIndex={0}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  rename(segment.speaker_label, names.get(segment.speaker_label) ?? null);
                                }}
                              >
                                Rename speaker
                              </span>
                            </span>
                            <p className="turn-text">{segment.text}</p>
                          </span>
                        </button>
                      );
                    })}
                  </div>
                </>
              ) : (
                <div className="clean-read">
                  <p className="clean-read-note">
                    Cleaned prose from a separate pass. It has no speaker labels and no
                    timestamps, and its wording differs slightly from the transcript.
                  </p>
                  {(meeting.clean_text ?? '').split('\n\n').map((para, i) => (
                    <p key={i}>{para}</p>
                  ))}
                </div>
              )}
            </>
          )}
        </main>

        <RecapPanel
          recap={recap}
          job={recapJob?.id === watched?.id ? watched : recapJob}
          onSeek={(segmentId) => {
            const target = segments.find((s) => s.id === segmentId);
            if (target) seekTo(target.start_ms);
          }}
        />
      </div>

      {error && meeting && <p className="error-toast">{error}</p>}

      {meeting.status === 'ready' && (
        <div className="player">
          <audio
            ref={audioRef}
            src={api.audioUrl(meetingId)}
            onTimeUpdate={(e) => setCurrentMs(e.currentTarget.currentTime * 1000)}
            onPlay={() => setPlaying(true)}
            onPause={() => setPlaying(false)}
            preload="metadata"
          />
          <button
            className="play-btn"
            aria-label={playing ? 'Pause' : 'Play'}
            onClick={() => {
              const audio = audioRef.current;
              if (!audio) return;
              if (playing) audio.pause();
              else audio.play().catch(() => undefined);
            }}
          >
            {playing ? '❙❙' : '▶'}
          </button>
          <div className="scrub">
            <span className="scrub-time">{formatTime(currentMs)}</span>
            <div
              className="scrub-track"
              onClick={(e) => {
                if (!meeting.duration_ms) return;
                const box = e.currentTarget.getBoundingClientRect();
                seekTo(((e.clientX - box.left) / box.width) * meeting.duration_ms);
              }}
            >
              <div className="scrub-fill" style={{ width: `${progressPct}%` }} />
              <div className="scrub-dot" style={{ left: `${progressPct}%` }} />
            </div>
            <span className="scrub-time">{formatTime(meeting.duration_ms ?? 0)}</span>
          </div>
        </div>
      )}
    </>
  );
}

/** Real job state — a stage, a percentage, and a reason when it fails. */
function JobState({ job }: { job: { status: string; stage?: string | null; progress: number; error?: string | null } | null }) {
  if (!job) return null;
  if (job.status === 'failed') {
    return (
      <div className="job-failed">
        <p className="error-text">{job.error ?? 'Transcription failed.'}</p>
      </div>
    );
  }
  return (
    <div className="job-inline">
      <div className="job-row">
        <span>{job.stage ?? 'Working'}</span>
        <span className="job-count">{job.progress}%</span>
      </div>
      <div className="job-bar"><div className="job-fill" style={{ width: `${job.progress}%` }} /></div>
    </div>
  );
}
